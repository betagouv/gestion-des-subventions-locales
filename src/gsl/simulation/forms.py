from logging import getLogger

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.forms import ModelForm
from dsfr.forms import DsfrBaseForm

from gsl.core.forms import CommaSeparatedModelMultipleChoiceField
from gsl.core.models import BulkActionsJob, Collegue
from gsl.core.templatetags.gsl_filters import euro
from gsl.historique.models import ProjetAction
from gsl.programmation.models import Enveloppe
from gsl.projet.constants import ProjetStatus
from gsl.projet.models import (
    EnveloppeProjet,
    Projet,
)
from gsl.projet.utils.utils import compute_taux

from .models import (
    BULK_STATUS_ACTION,
    Simulation,
    SimulationProjet,
)
from .table_columns import columns_for_dotation

logger = getLogger(__name__)


def _add_enveloppe_projets_to_simulation(simulation: Simulation):
    selected_enveloppe_projet = (
        EnveloppeProjet.objects.active()
        .for_perimetre(simulation.enveloppe.perimetre)
        .for_dotation(simulation.enveloppe.dotation)
        .for_campagne(simulation.enveloppe.annee)
        .select_related(
            "projet",
            "projet__dossier_ds",
        )
    )

    for enveloppe_projet in selected_enveloppe_projet:
        SimulationProjet.objects.create_or_update_for(enveloppe_projet, simulation)


class SimulationForm(DsfrBaseForm, ModelForm):
    def __init__(self, *args, user, campagne: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["enveloppe"].queryset = (
            Enveloppe.objects.for_campagne(campagne)
            .for_user(user)
            .order_by(
                "dotation",
                "-perimetre__region",
                "-perimetre__departement",
                "-perimetre__arrondissement",
            )
        )

    def save(self, commit=True):
        self.instance.created_by = self.user
        instance: Simulation = super().save(commit=commit)
        _add_enveloppe_projets_to_simulation(instance)
        return instance

    class Meta:
        model = Simulation
        fields = ["title", "enveloppe"]


class SimulationRenameForm(DsfrBaseForm, ModelForm):
    class Meta:
        model = Simulation
        fields = ["title"]


class SimulationProjetForm(ModelForm, DsfrBaseForm):
    assiette = forms.DecimalField(
        label="Montant des dépenses éligibles retenues (€)",
        help_text="Cette valeur est identique sur toutes les simulations de cette dotation.",
        max_digits=12,
        decimal_places=2,
        min_value=0,
        required=False,
        localize=True,
        widget=forms.TextInput(
            attrs={
                "form": "simulation-projet-form",
                "min": 0,
                "data-bind-amount-fields-target": "assiette",
                "data-action": "blur->bind-amount-fields#formatAssiette input->bind-amount-fields#onAssietteInput",
            }
        ),
    )

    montant = forms.DecimalField(
        label="Montant prévisionnel accordé (€)",
        max_digits=12,
        decimal_places=2,
        min_value=0,
        required=False,
        localize=True,
        widget=forms.TextInput(
            attrs={
                "form": "simulation-projet-form",
                "min": 0,
                "data-bind-amount-fields-target": "montant",
                "data-action": "blur->bind-amount-fields#formatMontant input->bind-amount-fields#onMontantInput",
            }
        ),
    )

    taux = forms.DecimalField(
        label="Taux de subvention (%)",
        max_digits=6,
        decimal_places=3,
        min_value=0,
        max_value=100,
        required=False,
        localize=True,
        widget=forms.TextInput(
            attrs={
                "form": "simulation-projet-form",
                "min": 0,
                "max": 100,
                "data-bind-amount-fields-target": "taux",
                "data-action": "blur->bind-amount-fields#formatTaux input->bind-amount-fields#onTauxInput",
            }
        ),
    )

    class Meta:
        model = SimulationProjet
        fields = ["assiette", "montant", "taux"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["taux"].initial = self.instance.taux

        enveloppe_projet = (
            self.instance.enveloppe_projet
            if self.instance and self.instance.enveloppe_projet
            else None
        )
        if enveloppe_projet:
            self.fields["assiette"].initial = enveloppe_projet.assiette

    def clean(self):
        """
        Si le montant et/ou l'assiette a changé, on recalcule le taux.
        Sinon, on regarde si le taux a changé. Si oui, on recalcule le montant.
        """
        cleaned_data = super().clean()
        simulation_projet = self.instance
        enveloppe_projet: EnveloppeProjet = self.instance.enveloppe_projet

        if enveloppe_projet.is_notified:
            financial_fields_changed = any(
                field in self.changed_data for field in ("assiette", "montant", "taux")
            )
            if financial_fields_changed:
                raise ValidationError(
                    "Les montants d'un projet déjà notifié ne peuvent être modifiés."
                )

        if cleaned_data.get("montant") is None:
            cleaned_data["montant"] = 0

        if "assiette" in self.changed_data or "montant" in self.changed_data:
            assiette = cleaned_data.get("assiette")
            if assiette is None:
                assiette = enveloppe_projet.dossier_ds.finance_cout_total

            computed_taux = compute_taux(
                cleaned_data.get("montant"), assiette, decimals=3
            )

            if computed_taux != self.fields["taux"].initial:
                self.changed_data.append("taux")

            cleaned_data["taux"] = computed_taux

        else:
            if "taux" in self.changed_data:
                computed_montant = (
                    simulation_projet.enveloppe_projet.compute_montant_from_taux(
                        cleaned_data.get("taux")
                    )
                )
                cleaned_data["montant"] = computed_montant

        enveloppe_projet.assiette = cleaned_data.get("assiette")
        enveloppe_projet.full_clean(exclude=["detr_avis_commission"])

        return cleaned_data

    @transaction.atomic
    def save(self, commit=True) -> tuple[SimulationProjet, str | None]:
        instance: SimulationProjet = super().save(commit=False)
        if not commit:
            return instance

        if instance.enveloppe_projet.status == ProjetStatus.ACCEPTED:
            instance.enveloppe_projet.accept(
                montant=instance.montant,
                enveloppe=instance.enveloppe,
                user=self.user,
            )

        instance.save()
        instance.enveloppe_projet.save()

        return instance


class SimulationProjetStatusForm(DsfrBaseForm, forms.ModelForm):
    """
    Centralizes every SimulationProjet status transition, for both the
    simulation-only pending statuses and the final programmation statuses
    (ACCEPTED/REFUSED/DISMISSED). Behaviour is selected from the injected
    `status` kwarg; shared by SimulationProjetStatusUpdateView,
    the bulk status job and ProgrammationStatusUpdateView.
    """

    def __init__(self, *args, status=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.status = status

    def clean(self):
        cleaned_data = super().clean()
        if self.status == SimulationProjet.STATUS_ACCEPTED:
            errors = []
            enveloppe_projet = self.instance.enveloppe_projet
            assiette = enveloppe_projet.assiette
            montant = self.instance.montant
            if assiette is None:
                errors.append(
                    ValidationError(
                        "L'assiette subventionnable est manquante.",
                        code="missing_assiette",
                    )
                )
            elif montant is not None and assiette < montant:
                errors.append(
                    ValidationError(
                        f"L'assiette subventionnable ({euro(assiette)}) est "
                        f"inférieure au montant accordé ({euro(montant)}).",
                        code="montant_exceeds_assiette",
                    )
                )
            if errors:
                raise ValidationError(errors)
        return cleaned_data

    @property
    def error_message(self) -> str:
        return "; ".join(
            message for messages in self.errors.values() for message in messages
        )

    @transaction.atomic
    def save(self, user: Collegue, commit=True):
        if self.status == SimulationProjet.STATUS_ACCEPTED:
            self.instance.enveloppe_projet.accept(
                montant=self.instance.montant,
                enveloppe=self.instance.enveloppe,
                user=user,
            )
        elif self.status == SimulationProjet.STATUS_REFUSED:
            self.instance.enveloppe_projet.refuse(
                enveloppe=self.instance.enveloppe, actor=user
            )
        elif self.status == SimulationProjet.STATUS_DISMISSED:
            self.instance.enveloppe_projet.dismiss(
                enveloppe=self.instance.enveloppe, actor=user
            )
        elif (
            self.status in SimulationProjet.SIMULATION_PENDING_STATUSES
            and self.instance.status not in SimulationProjet.SIMULATION_PENDING_STATUSES
        ):
            self.instance.enveloppe_projet = (
                self.instance.enveloppe_projet.set_back_status_to_processing(user)
            )

        self.instance.enveloppe_projet.save()
        self.instance.status = self.status
        self.instance.save()

        return self.instance

    class Meta:
        model = SimulationProjet
        fields = ()


class AssietteSingleFieldForm(forms.ModelForm):
    def __init__(self, *args, simulation_projet, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.simulation_projet = simulation_projet
        self.user = user

    @transaction.atomic
    def save(self, commit=True):
        super().save(commit=commit)

        if self.instance.status == ProjetStatus.ACCEPTED:
            self.instance.accept(
                montant=self.simulation_projet.montant,
                enveloppe=self.simulation_projet.enveloppe,
                user=self.user,
            )
            self.instance.save()

        if "assiette" in self.changed_data:
            ProjetAction.objects.create(
                projet=self.instance.projet,
                action_type=ProjetAction.TYPE_ASSIETTE_MODIFIED,
                actor=self.user,
                source=ProjetAction.SOURCE_TURGOT,
                dotation=self.instance.dotation,
                euro_field_value=self.cleaned_data.get("assiette"),
                form_id=f"{type(self).__module__}.{type(self).__qualname__}",
            )

    class Meta:
        model = EnveloppeProjet
        fields = ["assiette"]
        localized_fields = ["assiette"]


class MontantSingleFieldForm(forms.ModelForm):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    @transaction.atomic
    def save(self, commit=True):
        super().save(commit=commit)

        if self.instance.status == SimulationProjet.STATUS_ACCEPTED:
            self.instance.enveloppe_projet.accept(
                montant=self.instance.montant,
                enveloppe=self.instance.enveloppe,
                user=self.user,
            )
            self.instance.enveloppe_projet.save()

    class Meta:
        model = SimulationProjet
        fields = ["montant"]
        localized_fields = ["montant"]


class TauxSingleFieldForm(forms.ModelForm):
    taux = forms.DecimalField(
        max_digits=6,
        decimal_places=3,
        min_value=0,
        max_value=100,
        localize=True,
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if not self.is_bound:
            taux = self.instance.taux
            if taux is not None:
                taux = round(taux, 3)
            self.fields["taux"].initial = taux

    def clean(self):
        cleaned_data = super().clean()
        taux = cleaned_data.get("taux")
        if taux is not None:
            self.instance.montant = (
                self.instance.enveloppe_projet.compute_montant_from_taux(taux)
            )
        return cleaned_data

    @transaction.atomic
    def save(self, commit=True):
        simulation_projet = self.instance
        new_montant = simulation_projet.enveloppe_projet.compute_montant_from_taux(
            self.cleaned_data["taux"]
        )
        simulation_projet.montant = new_montant
        simulation_projet.save()

        if simulation_projet.status == SimulationProjet.STATUS_ACCEPTED:
            enveloppe_projet = simulation_projet.enveloppe_projet
            enveloppe_projet.accept(
                montant=simulation_projet.montant,
                enveloppe=simulation_projet.enveloppe,
                user=self.user,
            )
            enveloppe_projet.save()
            simulation_projet.refresh_from_db()

    class Meta:
        model = SimulationProjet
        fields = []


class CommentSingleFieldForm(forms.ModelForm):
    value = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, comment_number, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.comment_number = comment_number
        self.user = user
        field_name = f"comment_{comment_number}"
        self.fields["value"].initial = getattr(self.instance, field_name, "")

    def save(self, commit=True):
        field_name = f"comment_{self.comment_number}"
        setattr(self.instance, field_name, self.cleaned_data["value"])
        if commit:
            self.instance.save(update_fields=[field_name])
        return self.instance

    class Meta:
        model = Projet
        fields = []


class SimulationColumnsVisibilityForm(forms.ModelForm):
    class Meta:
        model = Simulation
        fields = ("columns_visibility",)

    def clean_columns_visibility(self):
        displayed = set(self.data.getlist("columns"))
        return {
            column.css_key: column.css_key in displayed
            for column in columns_for_dotation(self.instance.dotation)
            if column.hideable
        }


ALREADY_RUNNING = "Un traitement est déjà en cours sur cette simulation."


def bulk_status_lock_key(simulation: Simulation) -> str:
    return f"simulation:{simulation.pk}"


class BulkStatusLaunchForm(DsfrBaseForm, forms.Form):
    """
    Validates the menu POST: keeps the checked rows of the simulation that can
    still take the target status.
    """

    action = BULK_STATUS_ACTION
    simulation = forms.ModelChoiceField(
        queryset=Simulation.objects.none(), widget=forms.HiddenInput
    )
    target_status = forms.ChoiceField(
        choices=SimulationProjet.STATUS_CHOICES, widget=forms.HiddenInput
    )
    ids = CommaSeparatedModelMultipleChoiceField(
        queryset=SimulationProjet.objects.none(),
        required=False,
    )

    def __init__(self, *args, user, dotation, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["simulation"].queryset = Simulation.objects.visible_for_user(
            user
        ).filter(enveloppe__dotation=dotation)
        self.fields["ids"].queryset = (
            SimulationProjet.objects.active()
            .in_user_perimeter(user)
            .select_related(
                "enveloppe_projet",
                "enveloppe_projet__projet",
                "enveloppe_projet__projet__dossier_ds",
                "simulation",
                "simulation__enveloppe",
            )
        )

    @staticmethod
    def applies_to(simulation_projet) -> bool:
        return not simulation_projet.enveloppe_projet.is_notified

    def clean(self):
        cleaned_data = super().clean()
        simulation = cleaned_data.get("simulation")
        target_status = cleaned_data.get("target_status")
        if simulation is None or target_status is None:
            return cleaned_data
        if not self.user.ds_id:
            raise ValidationError(
                "Votre compte n'est pas relié à un profil Démarches Numériques. "
                "Veuillez demander à l'administrateur·ice de vous ajouter au "
                "groupe d'utilisateur·ices de ces projets pour pouvoir modifier.",
                code="missing_ds_profile",
            )
        if (
            BulkActionsJob.objects.unfinished()
            .filter(action=self.action, lock_key=bulk_status_lock_key(simulation))
            .exists()
        ):
            raise ValidationError(ALREADY_RUNNING, code="already_running")

        selected = [
            simulation_projet
            for simulation_projet in cleaned_data.get("ids", [])
            if simulation_projet.simulation_id == simulation.pk
        ]
        modifiable = []
        blockers = []
        for simulation_projet in selected:
            if not self.applies_to(simulation_projet):
                continue
            status_form = SimulationProjetStatusForm(
                data={}, instance=simulation_projet, status=target_status
            )
            if status_form.is_valid():
                modifiable.append(simulation_projet)
            else:
                blockers.append((str(simulation_projet), status_form.error_message))
        if not modifiable:
            raise ValidationError("Aucun projet modifiable.", code="no_projects")
        cleaned_data["ids"] = modifiable
        cleaned_data["skipped_count"] = len(selected) - len(modifiable) - len(blockers)
        cleaned_data["blockers"] = blockers
        return cleaned_data


class BulkStatusConfirmForm(DsfrBaseForm, forms.Form):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def save(self, simulation, target_status, simulation_projets) -> BulkActionsJob:
        return BulkActionsJob.objects.create(
            action=BULK_STATUS_ACTION,
            created_by=self.user,
            object_ids=sorted(
                simulation_projet.pk for simulation_projet in simulation_projets
            ),
            params={"simulation_id": simulation.pk, "target_status": target_status},
            lock_key=bulk_status_lock_key(simulation),
        )
