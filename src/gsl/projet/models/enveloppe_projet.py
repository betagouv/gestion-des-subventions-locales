import logging
from collections import Counter
from functools import cached_property
from typing import TYPE_CHECKING, List, Optional

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models, transaction
from django.db.models import (
    Case,
    Exists,
    OuterRef,
    Q,
    Value,
    When,
)
from django.template.defaultfilters import pluralize
from django.utils import timezone
from django_fsm import FSMField, TransitionNotAllowed, transition

from dn.sync.models import Dotation
from dn.sync.services import DsService
from gsl.chorus.models import SuiviFinancier
from gsl.core.campagne import CAMPAGNES
from gsl.core.models import BaseModel, Collegue, Perimetre
from gsl.historique.models import ProjetAction
from gsl.notification.models import GeneratedDocument, UploadedDocument

from ..constants import (
    MIN_DEMANDE_MONTANT_FOR_AVIS_DETR,
    NotificationStatus,
    ProjetStatus,
)
from ..utils.utils import compute_taux, floatize

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from gsl.programmation.models import Enveloppe
    from gsl.simulation.models import SimulationProjet


def _has_document(model, *types):
    return Exists(model.objects.filter(enveloppe_projet=OuterRef("pk"), type__in=types))


class EnveloppeProjetQuerySet(models.QuerySet):
    def for_dotation(self, dotation: Dotation):
        return self.filter(enveloppe__dotation=dotation)

    def for_campagne(self, annee: int):
        return self.filter(enveloppe__annee=annee)

    def programmees(self):
        return self.filter(status__in=ProjetStatus.FINAL)

    def not_notified(self):
        return self.filter(notified_at__isnull=True)

    def in_most_recent_campagne(self):
        """On the most recent campagne of their projet."""
        return self.exclude(
            Exists(
                EnveloppeProjet.objects.filter(
                    projet=OuterRef("projet"),
                    enveloppe__annee__gt=OuterRef("enveloppe__annee"),
                )
            )
        )

    def without_signed_document(self):
        return (
            self.programmees()
            .filter(status=ProjetStatus.ACCEPTED)
            .exclude(
                uploaded_documents__type=UploadedDocument.Type.LETTRE_ET_ARRETE_SIGNES
            )
        )

    def active(self):
        return self.filter(projet__dossier_ds__is_active=True)

    def visible_to_user(self, user: Collegue):
        if user.is_staff:
            return self.all()
        return self.filter(projet__in=Projet.objects.for_user(user))

    def for_perimetre(self, perimetre: Perimetre | None):
        return self.filter(projet__in=Projet.objects.for_perimetre(perimetre))

    def annotate_notification_status(self):
        return self.annotate(
            _notification_status=Case(
                When(status=ProjetStatus.PROCESSING, then=Value(None)),
                When(
                    notified_at__isnull=False,
                    then=Value(NotificationStatus.NOTIFIED),
                ),
                When(
                    _has_document(
                        UploadedDocument,
                        UploadedDocument.Type.LETTRE_ET_ARRETE_SIGNES,
                        UploadedDocument.Type.LETTRE_REFUS_SIGNEE,
                    ),
                    then=Value(NotificationStatus.TO_NOTIFY),
                ),
                When(
                    _has_document(GeneratedDocument, GeneratedDocument.Type.ARRETE)
                    & _has_document(GeneratedDocument, GeneratedDocument.Type.LETTRE),
                    status=ProjetStatus.ACCEPTED,
                    then=Value(NotificationStatus.TO_SIGN),
                ),
                When(
                    _has_document(
                        GeneratedDocument, GeneratedDocument.Type.LETTRE_REFUS
                    ),
                    status__in=ProjetStatus.NEGATIVE,
                    then=Value(NotificationStatus.TO_SIGN),
                ),
                default=Value(NotificationStatus.TO_GENERATE),
                output_field=models.CharField(null=True),
            )
        )

    def fill_empty_ej_from_chorus(self):
        ej_by_dn_and_dotation = {
            (row["dn"], row["dotation"]): row["ej"]
            for row in SuiviFinancier.objects.single_ej_by_dn_and_dotation()
        }
        empty = self.filter(ej="").values_list(
            "pk", "projet__dossier_ds__ds_number", "enveloppe__dotation"
        )
        to_update = [
            EnveloppeProjet(pk=pk, ej=ej_by_dn_and_dotation[(dn, dotation)])
            for pk, dn, dotation in empty
            if (dn, dotation) in ej_by_dn_and_dotation
        ]
        self.bulk_update(to_update, ["ej"], batch_size=2000)


class EnveloppeProjetManager(models.Manager.from_queryset(EnveloppeProjetQuerySet)):
    def get_queryset(self):
        return super().get_queryset().select_related("enveloppe")

    def create_for(
        self, projet: "Projet", enveloppe: "Enveloppe", **kwargs
    ) -> "EnveloppeProjet":
        return self.create(
            projet=projet,
            enveloppe=enveloppe,
            detr_avis_commission=projet.dossier_ds.detr_avis_commission_for(
                enveloppe.dotation
            ),
            **kwargs,
        )

    @transaction.atomic
    def supersede(self, ancien: "EnveloppeProjet") -> "EnveloppeProjet":
        """The former one is kept untouched (with its documents) as history, and
        replaced by a new courant one, in processing."""
        from gsl.simulation.models import SimulationProjet

        ancien.is_courant = False
        ancien.save(update_fields=["is_courant"])
        nouveau = self.create(
            projet=ancien.projet,
            enveloppe=ancien.enveloppe,
            assiette=ancien.assiette,
            detr_avis_commission=ancien.detr_avis_commission,
            ej=ancien.ej,
        )
        ancien.simulationprojet_set.update(
            enveloppe_projet=nouveau, status=SimulationProjet.STATUS_PROCESSING
        )
        return nouveau


class EnveloppeProjetCourantManager(EnveloppeProjetManager):
    def get_queryset(self):
        return super().get_queryset().filter(is_courant=True)


class EnveloppeProjet(BaseModel):
    projet = models.ForeignKey("gsl_projet.Projet", on_delete=models.CASCADE)
    # TODO pr_dotation put back protected=True, once every status transition is handled ?
    status = FSMField(
        "Statut",
        choices=ProjetStatus,
        default=ProjetStatus.PROCESSING,
    )
    assiette = models.DecimalField(
        "Assiette subventionnable",
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        blank=True,
        null=True,
    )
    detr_avis_commission = models.BooleanField(
        "Avis commission DETR",
        help_text="Pour les projets de plus de 100 000 €",
        null=True,
    )
    enveloppe = models.ForeignKey(
        "gsl_programmation.Enveloppe",
        verbose_name="Enveloppe",
        on_delete=models.PROTECT,
    )
    montant = models.DecimalField(
        "Montant", max_digits=14, decimal_places=2, blank=True, null=True
    )
    date_programmation = models.DateTimeField(
        "Date de programmation", blank=True, null=True
    )
    is_courant = models.BooleanField("Courant", default=True)
    date_changement_statut = models.DateTimeField(
        "Date de changement de statut",
        help_text="Date du dernier changement de statut, ou de la création. Un "
        "changement fait dans Turgot qui renvoie le dossier en instruction sur "
        "Démarche Numérique porte la date de ce retour en instruction, donnée par "
        "Démarche Numérique.",
        default=timezone.now,
    )
    notified_at = models.DateTimeField("Date de notification", null=True, blank=True)
    ej = models.CharField("Engagement juridique", max_length=20, blank=True)

    objects = EnveloppeProjetCourantManager()
    all_objects = EnveloppeProjetManager()

    class Meta:
        default_manager_name = "objects"
        verbose_name = "Enveloppe projet"
        verbose_name_plural = "Enveloppes projet"
        constraints = (
            models.UniqueConstraint(
                fields=("projet", "enveloppe"),
                condition=Q(is_courant=True),
                name="un_seul_enveloppe_projet_courant_par_enveloppe",
                violation_error_message="Ce projet a déjà un enveloppe projet courant "
                "sur cette enveloppe.",
            ),
            models.CheckConstraint(
                condition=Q(
                    status=ProjetStatus.PROCESSING,
                    montant__isnull=True,
                    date_programmation__isnull=True,
                )
                | Q(
                    status=ProjetStatus.ACCEPTED,
                    montant__isnull=False,
                    date_programmation__isnull=False,
                )
                | Q(
                    status__in=ProjetStatus.NEGATIVE,
                    montant__isnull=True,
                    date_programmation__isnull=False,
                ),
                name="montant_et_date_selon_statut",
                violation_error_message="Une dotation en traitement ne porte ni montant "
                "ni date de programmation, une dotation acceptée porte les deux, et une "
                "dotation refusée ou classée sans suite porte une date de programmation "
                "mais pas de montant.",
            ),
        )

    def __str__(self):
        return f"Projet {self.projet_id} - Dotation {self.dotation}"

    def clean_fields(self, exclude=None):
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as e:
            errors = e.update_error_dict({})
        else:
            errors = {}

        if "detr_avis_commission" not in exclude:
            self._validate_detr_avis_commission(errors)

        if "assiette" not in exclude:
            if (
                self.dossier_ds.finance_cout_total
                and self.assiette
                and self.dossier_ds.finance_cout_total < self.assiette
            ):
                errors["assiette"] = (
                    "L'assiette doit être inférieure ou égale au coût total du projet."
                )

        if errors:
            raise ValidationError(errors)

    def clean(self):
        super().clean()

        errors = {}
        self._validate_montant(errors)
        self._validate_enveloppe(errors)
        if errors:
            raise ValidationError(errors)

    def _validate_montant(self, errors):
        if self.status in ProjetStatus.NEGATIVE:
            if self.montant is not None:
                errors["montant"] = [
                    "Un projet refusé ou classé sans suite ne doit pas porter de montant."
                ]
            return

        if not self.montant:
            return

        if self.assiette is not None:
            if self.montant > self.assiette:
                errors["montant"] = [
                    "Le montant de la programmation ne peut pas être supérieur à l'assiette du projet pour cette dotation."
                ]
        elif (
            self.dossier_ds.finance_cout_total
            and self.montant > self.dossier_ds.finance_cout_total
        ):
            errors["montant"] = [
                "Le montant de la programmation ne peut pas être supérieur au coût total du projet pour cette dotation."
            ]

    def _validate_enveloppe(self, errors):
        if self.enveloppe.is_deleguee:
            errors["enveloppe"] = [
                "Une programmation ne peut pas être faite sur une enveloppe déléguée."
                "Il faut programmer sur l'enveloppe mère."
            ]

        if not self.enveloppe.perimetre.contains_or_equal(self.projet.perimetre):
            errors["enveloppe"] = [
                "Le périmètre de l'enveloppe ne contient pas le périmètre du projet."
            ]

    def _validate_detr_avis_commission(self, errors):
        if self.detr_avis_commission is None:
            return

        if self.dotation == Dotation.DSIL:
            errors["detr_avis_commission"] = (
                "L'avis de la commission DETR ne doit être renseigné que pour les projets DETR."
            )

        if (
            self.dossier_ds.demande_montant is not None
            and self.dossier_ds.demande_montant < MIN_DEMANDE_MONTANT_FOR_AVIS_DETR
        ):
            errors["detr_avis_commission"] = (
                f"L'avis de la commission DETR ne doit être renseigné que pour les projets DETR dont le montant demandé est supérieur ou égal à {MIN_DEMANDE_MONTANT_FOR_AVIS_DETR}."
            )

    def save(self, *args, **kwargs):
        if self._state.adding and self.assiette is None:
            dossier = self.dossier_ds
            annotation_assiette = dossier.annotations_for(self.dotation).assiette
            self.assiette = (
                annotation_assiette
                if annotation_assiette is not None
                else dossier.finance_cout_total
            )
        super().save(*args, **kwargs)

    @property
    def dotation(self) -> Dotation:
        return self.enveloppe.dotation

    @property
    def annee(self) -> Dotation:
        return self.enveloppe.annee

    @property
    def dossier_ds(self):
        return self.projet.dossier_ds

    @property
    def is_notified(self) -> bool:
        return self.notified_at is not None

    @property
    def is_programmee(self) -> bool:
        return self.status in ProjetStatus.FINAL

    @property
    def can_be_deleted(self) -> bool:
        """Only while in processing, and never the last enveloppe projet of its
        projet: a projet keeps at least one dotation."""
        return (
            self.status == ProjetStatus.PROCESSING
            and self.projet.enveloppeprojet_set.exclude(pk=self.pk).exists()
        )

    @property
    def can_be_set_back_to_processing(self) -> bool:
        """Only once programmed, and on the most recent campagne of its projet: the
        older campagnes are closed."""
        return self.is_programmee and self.is_in_most_recent_campagne

    @property
    def is_in_most_recent_campagne(self) -> bool:
        """Same rule as `EnveloppeProjetQuerySet.in_most_recent_campagne`."""
        return not self.projet.enveloppeprojet_set.filter(
            enveloppe__annee__gt=self.enveloppe.annee
        ).exists()

    @property
    def annee_suivante(self) -> int:
        return self.enveloppe.annee + 1

    @property
    def can_be_reported(self) -> bool:
        """Refused or dismissed and notified, while the next campagne is open and does
        not hold this dotation yet."""
        return (
            self.status in ProjetStatus.NEGATIVE
            and self.is_notified
            and self.annee_suivante in CAMPAGNES
            and not self.projet.enveloppeprojet_set.filter(
                enveloppe__dotation=self.dotation,
                enveloppe__annee=self.annee_suivante,
            ).exists()
        )

    @property
    def annees_de_bascule(self) -> list[int]:
        """Its year and the adjacent ones, among the campagnes open in Turgot."""
        annee = self.enveloppe.annee
        return [a for a in (annee - 1, annee, annee + 1) if a in CAMPAGNES]

    @property
    def annees_occupees(self) -> set[int]:
        """The years on which the projet already holds this dotation."""
        return set(
            self.projet.enveloppeprojet_set.exclude(pk=self.pk)
            .filter(enveloppe__dotation=self.dotation)
            .values_list("enveloppe__annee", flat=True)
        )

    @property
    def other_dotations_in_the_same_campagne(self) -> List["EnveloppeProjet"]:
        # Python side filtering so we benefit from prefetching
        return [
            d
            for d in self.projet.enveloppeprojet_set.all()
            if d.pk != self.pk and d.enveloppe.annee == self.enveloppe.annee
        ]

    @property
    def other_accepted_dotations(self) -> List[Dotation]:
        return [
            d.dotation
            for d in self.projet.enveloppeprojet_set.all()
            if d.pk != self.pk and d.status == ProjetStatus.ACCEPTED
        ]

    @property
    def last_updated_simulation_projet(self) -> Optional["SimulationProjet"]:
        """
        We use python side sort so we benefit from prefetching !
        """
        simulations = sorted(
            self.simulationprojet_set.all(),
            key=lambda s: s.updated_at,
            reverse=True,
        )
        return simulations[0] if len(simulations) else None

    @property
    def assiette_or_cout_total(self):
        if self.assiette is not None:
            return self.assiette
        return self.dossier_ds.finance_cout_total

    def compute_montant_from_taux(self, new_taux):
        from decimal import Decimal, InvalidOperation

        try:
            assiette = self.assiette_or_cout_total
            new_montant = (assiette * Decimal(new_taux) / 100) if assiette else 0
            new_montant = round(new_montant, 2)
            return max(min(new_montant, self.assiette_or_cout_total), 0)
        except TypeError:
            return 0
        except InvalidOperation:
            return 0

    @property
    def taux_de_subvention_sollicite(self) -> float | None:
        if (
            self.assiette_or_cout_total is not None
            and self.dossier_ds.demande_montant is not None
            and self.assiette_or_cout_total > 0
        ):
            return self.dossier_ds.demande_montant * 100 / self.assiette_or_cout_total
        return None

    @property
    def categorie_label(self) -> str:
        dossier_ds = self.projet.dossier_ds
        if self.dotation == Dotation.DSIL:
            categorie = dossier_ds.demande_categorie_dsil
            return categorie.label if categorie else ""
        if dossier_ds.demande_has_categorie_detr is False:
            return "Hors catégorie"
        categorie = dossier_ds.demande_categorie_detr
        return categorie.complete_label if categorie else ""

    @property
    def montant_retenu(self) -> float | None:
        return self.montant

    @property
    def taux_retenu(self) -> float | None:
        if self.montant is None:
            return None
        return compute_taux(self.montant, self.assiette_or_cout_total)

    @property
    def notification_status(self) -> str | None:
        if hasattr(self, "_notification_status"):
            return self._notification_status

        return (
            EnveloppeProjet.objects.annotate_notification_status()
            .values_list("_notification_status", flat=True)
            .get(pk=self.pk)
        )

    @property
    def is_treated(self) -> bool:
        return self.is_programmee

    def generated_document(self, type: str) -> GeneratedDocument | None:
        return self.generated_documents.filter(type=type).first()

    @property
    def decision_documents(self) -> frozenset[GeneratedDocument.Type]:
        if self.status == ProjetStatus.ACCEPTED:
            return frozenset(
                {GeneratedDocument.Type.ARRETE, GeneratedDocument.Type.LETTRE}
            )
        if self.status in ProjetStatus.NEGATIVE:
            return frozenset({GeneratedDocument.Type.LETTRE_REFUS})
        return frozenset()

    @cached_property
    def documents_summary(self):
        uploaded = Counter(
            UploadedDocument.Type(doc.type) for doc in self.uploaded_documents.all()
        )
        superseded = {
            source_type
            for document_type in uploaded
            for source_type in document_type.reattach_source_document_types
        }
        generated = [
            GeneratedDocument.Type(doc.type)
            for doc in self.generated_documents.all()
            if doc.type not in superseded
        ]

        summary = [
            f"1 {document_type.short_name.lower()}"
            for document_type in sorted(
                generated, key=list(GeneratedDocument.Type).index
            )
        ]
        for document_type in sorted(uploaded, key=list(UploadedDocument.Type).index):
            count = uploaded[document_type]
            summary.append(f"{count} {document_type.label.lower()}{pluralize(count)}")
        return summary

    @transition(field=status, source="*", target=ProjetStatus.ACCEPTED)
    def accept_without_ds_update(
        self, montant: float, enveloppe: "Enveloppe", actor=None
    ):
        from gsl.simulation.models import SimulationProjet

        if self.dotation != enveloppe.dotation:
            raise ValidationError(
                "La dotation du projet et de l'enveloppe ne correspondent pas."
            )

        status_is_changing = self.status != ProjetStatus.ACCEPTED
        previous_enveloppe = self.enveloppe
        previous_montant = self.montant

        SimulationProjet.objects.filter(enveloppe_projet=self).update(
            status=SimulationProjet.STATUS_ACCEPTED,
            montant=montant,
        )

        self.enveloppe = enveloppe.delegation_root
        self.montant = montant
        if self.date_programmation is None:
            self.date_programmation = timezone.now()

        source, created_at = self._status_change_source_and_created_at(actor)
        if status_is_changing:
            self.date_changement_statut = created_at
        if status_is_changing or previous_enveloppe != enveloppe.delegation_root:
            ProjetAction.objects.create(
                projet=self.projet,
                action_type=ProjetAction.TYPE_STATUS_CHANGE,
                actor=actor,
                source=source,
                created_at=created_at,
                dotation=self.dotation,
                status=ProjetStatus.ACCEPTED,
                euro_field_value=montant,
                enveloppe=enveloppe,
            )
        elif previous_montant is not None and previous_montant != montant:
            ProjetAction.objects.create(
                projet=self.projet,
                action_type=ProjetAction.TYPE_MONTANT_MODIFIED,
                actor=actor,
                source=source,
                created_at=created_at,
                dotation=self.dotation,
                euro_field_value=montant,
            )

    @transaction.atomic
    @transition(field=status, source="*", target=ProjetStatus.ACCEPTED)
    def accept(
        self,
        montant: float,
        enveloppe: "Enveloppe",
        user: Collegue,
    ):
        self.accept_without_ds_update(montant, enveloppe, actor=user)

        projet_dotation_checked = self.other_accepted_dotations
        ds_service = DsService()
        ds_service.update_ds_annotations_for_one_dotation(
            dossier=self.projet.dossier_ds,
            user=user,
            dotations_to_be_checked=[self.dotation] + projet_dotation_checked,
            annotations_dotation_to_update=self.dotation,
            assiette=floatize(self.assiette),
            montant=floatize(montant),
            taux=floatize(self.taux_retenu),
        )

    @transition(field=status, source="*", target=ProjetStatus.REFUSED)
    def refuse(self, enveloppe: "Enveloppe", actor=None):
        from gsl.simulation.models import SimulationProjet

        if self.dotation != enveloppe.dotation:
            raise ValidationError(
                "La dotation du projet et de l'enveloppe ne correspondent pas."
            )

        SimulationProjet.objects.filter(enveloppe_projet=self).update(
            status=SimulationProjet.STATUS_REFUSED,
            montant=0,
        )

        self.enveloppe = enveloppe.delegation_root
        self.montant = None
        if self.date_programmation is None:
            self.date_programmation = timezone.now()

        source, created_at = self._status_change_source_and_created_at(actor)
        self.date_changement_statut = created_at

        ProjetAction.objects.create(
            projet=self.projet,
            action_type=ProjetAction.TYPE_STATUS_CHANGE,
            actor=actor,
            source=source,
            created_at=created_at,
            dotation=self.dotation,
            status=ProjetStatus.REFUSED,
            enveloppe=enveloppe,
        )

    @transition(field=status, source="*", target=ProjetStatus.DISMISSED)
    def dismiss(self, enveloppe: "Enveloppe", actor=None):
        from gsl.simulation.models import SimulationProjet

        if self.dotation != enveloppe.dotation:
            raise ValidationError(
                "La dotation du projet et de l'enveloppe ne correspondent pas."
            )

        SimulationProjet.objects.filter(enveloppe_projet=self).update(
            status=SimulationProjet.STATUS_DISMISSED, montant=0
        )

        self.enveloppe = enveloppe.delegation_root
        self.montant = None
        if self.date_programmation is None:
            self.date_programmation = timezone.now()

        source, created_at = self._status_change_source_and_created_at(actor)
        self.date_changement_statut = created_at
        ProjetAction.objects.create(
            projet=self.projet,
            action_type=ProjetAction.TYPE_STATUS_CHANGE,
            actor=actor,
            source=source,
            created_at=created_at,
            dotation=self.dotation,
            status=ProjetStatus.DISMISSED,
            enveloppe=enveloppe,
        )

    def _status_change_source_and_created_at(self, actor=None):
        """
        Compute the `source` and `created_at` to use for the `ProjetAction`
        recorded by a status transition (accept/refuse/dismiss).

        When there is no `actor`, the change comes from a Démarches
        Numériques sync rather than a Turgot user, so the action is
        backdated to the DS processing date when we know it.
        """
        created_at = timezone.now()

        if actor is not None:
            return ProjetAction.SOURCE_TURGOT, created_at

        if self.dossier_ds.ds_date_traitement:
            created_at = self.dossier_ds.ds_date_traitement
        return ProjetAction.SOURCE_DN, created_at

    @transaction.atomic
    def set_back_status_to_processing_without_ds(self, actor=None) -> "EnveloppeProjet":
        if self.status not in ProjetStatus.FINAL:
            raise TransitionNotAllowed(
                f"Can't set back to processing from state '{self.status}'"
            )

        nouveau = EnveloppeProjet.objects.supersede(self)

        ProjetAction.objects.create(
            projet=self.projet,
            action_type=ProjetAction.TYPE_STATUS_CHANGE,
            actor=actor,
            source=ProjetAction.SOURCE_TURGOT
            if actor is not None
            else ProjetAction.SOURCE_DN,
            dotation=self.dotation,
            status=ProjetStatus.PROCESSING,
        )
        return nouveau

    @transaction.atomic
    def basculer(self, annee: int, actor: Collegue | None = None) -> None:
        """Moves this dotation, with its superseded history on the same enveloppe,
        to another campagne: only its enveloppe changes. No DN call."""
        from gsl.simulation.models import SimulationProjet

        if annee not in self.annees_de_bascule or annee == self.enveloppe.annee:
            raise ValidationError(
                f"Cette dotation ne peut pas être basculée sur la campagne {annee}."
            )
        if annee in self.annees_occupees:
            raise ValidationError(
                f"Le projet a déjà une dotation {self.dotation} sur la campagne "
                f"{annee}."
            )

        origine = self.enveloppe
        self.enveloppe = self.projet.root_enveloppe(self.dotation, annee)
        EnveloppeProjet.all_objects.filter(
            projet=self.projet, enveloppe=origine
        ).update(enveloppe=self.enveloppe)
        SimulationProjet.objects.reset_for_enveloppe_projet(self)
        # The DN sync only drives the most recent campagne: without this flag, it
        # would recreate there the requested dotations left on the other one.
        self.projet.dotations_updated_in_app = True
        self.projet.save(update_fields=["dotations_updated_in_app"])
        ProjetAction.objects.create(
            projet=self.projet,
            action_type=ProjetAction.TYPE_BASCULE,
            source=ProjetAction.SOURCE_TURGOT,
            actor=actor,
            dotation=self.dotation,
            enveloppe=self.enveloppe,
            details=str(origine.annee),
        )

    @transaction.atomic
    def report(self, user: Collegue) -> "EnveloppeProjet":
        """Creates the same dotation on the next campagne, in processing, without the
        avis of the commission. The dossier goes back to instruction on DN, whose
        sync would otherwise close the new dotation again."""
        from gsl.simulation.models import SimulationProjet

        nouveau = EnveloppeProjet.objects.create(
            projet=self.projet,
            enveloppe=self.projet.root_enveloppe(self.dotation, self.annee_suivante),
            assiette=self.assiette,
        )
        SimulationProjet.objects.reset_for_enveloppe_projet(nouveau)
        ProjetAction.objects.create(
            projet=self.projet,
            action_type=ProjetAction.TYPE_REPORT,
            actor=user,
            source=ProjetAction.SOURCE_TURGOT,
            dotation=self.dotation,
            enveloppe=nouveau.enveloppe,
            details=str(self.enveloppe.annee),
        )
        nouveau.repasser_le_dossier_en_instruction(user)
        return nouveau

    @transaction.atomic
    def set_back_status_to_processing(self, user: Collegue) -> "EnveloppeProjet":
        """Only this dotation goes back to processing: a dossier treated on DN goes
        back to instruction there, while the other dotations keep their status and
        their notification."""
        nouveau = self.set_back_status_to_processing_without_ds(actor=user)
        DsService().update_ds_annotations_for_one_dotation(
            dossier=self.projet.dossier_ds,
            user=user,
            dotations_to_be_checked=nouveau.other_accepted_dotations,
        )
        nouveau.repasser_le_dossier_en_instruction(user)
        return nouveau

    def repasser_le_dossier_en_instruction(self, user: Collegue) -> None:
        """This enveloppe projet has just changed in Turgot: a dossier treated on DN
        goes back to instruction there, and the enveloppe projet takes the DN date of
        this return, which tells the sync that Turgot triggered it. Called last in
        the transaction, so that a DN failure cancels everything. A dossier already
        back in instruction (eg. a second report) is left as it is."""
        if not self.dossier_ds.is_treated:
            return
        DsService().repasser_en_instruction(
            self.dossier_ds, user, enveloppe_projet=self
        )

    ## -------------------------- Following DN --------------------------

    @property
    def programmation_root_enveloppe(self) -> "Enveloppe":
        """A treatment coming from DN carries no campagne, so a dotation programmed
        from it lands on the year of its treatment date, not of its deposit. Unless
        the dotations were changed in Turgot, which then owns their campagne."""
        if self.projet.dotations_updated_in_app:
            return self.enveloppe
        return self.projet.root_enveloppe(
            self.dotation, self.dossier_ds.annee_de_traitement
        )

    def accept_from_dn(self) -> None:
        if self.dotation == Dotation.DETR:
            self.detr_avis_commission = True

        # We keep the previous enveloppe to avoid squashing a manual rectification.
        enveloppe = (
            self.enveloppe if self.is_programmee else self.programmation_root_enveloppe
        )
        self.accept_without_ds_update(
            montant=self._montant_from_dn(), enveloppe=enveloppe
        )
        self.save()

    def _montant_from_dn(self):
        montant = self.dossier_ds.annotations_for(self.dotation).montant
        if montant is None:
            logger.warning(
                "Montant is missing in dossier annotations",
                extra={
                    "dossier_ds_number": self.dossier_ds.ds_number,
                    "dotation": self.dotation,
                },
            )
            return 0
        return montant

    def close_from_dn(self, transition_method) -> None:
        transition_method(self, enveloppe=self.programmation_root_enveloppe)
        self.save()

    def update_montant_from_dn(self) -> None:
        montant = self.dossier_ds.annotations_for(self.dotation).montant
        if montant is None or montant == self.montant:
            return
        self.accept_without_ds_update(montant=montant, enveloppe=self.enveloppe)
        self.save()

    def update_assiette_from_dn(self) -> None:
        assiette = self.dossier_ds.annotations_for(self.dotation).assiette
        if assiette is None:
            return

        if self.assiette != assiette:
            ProjetAction.objects.create(
                projet=self.projet,
                action_type=ProjetAction.TYPE_ASSIETTE_MODIFIED,
                actor=None,
                source=ProjetAction.SOURCE_DN,
                dotation=self.dotation,
                euro_field_value=assiette,
            )

        self.assiette = assiette
        self.save()

    def update_ej_from_dn(self) -> None:
        ej = self.dossier_ds.annotations_for(self.dotation).ej.strip()
        if not ej or ej == self.ej:
            return
        self.ej = ej
        self.save(update_fields=["ej"])


# Imported last: projet.py imports this module at load time.
from .projet import Projet  # noqa: E402
