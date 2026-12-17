from datetime import datetime
from enum import Enum
from logging import getLogger
from typing import List

from django.core.exceptions import FieldDoesNotExist
from django.core.files.uploadedfile import UploadedFile
from django.utils import timezone

from dn.sync.ds_client import DsMutator
from dn.sync.exceptions import (
    DsServiceException,
    FieldError,
    InstructeurUnknown,
    UserRightsError,
)
from dn.sync.models import Dossier, Dotation, FieldMapping
from dn.sync.utils import most_recent_traitement
from gsl.core.models import Collegue
from gsl.historique.models import ProjetAction

logger = getLogger(__name__)


class Mutation(Enum):
    ACCEPT = ("dossierAccepter", Dossier.TraitementEvent.ACCEPTE)
    DISMISS = ("dossierClasserSansSuite", Dossier.TraitementEvent.CLASSE_SANS_SUITE)
    REFUSE = ("dossierRefuser", Dossier.TraitementEvent.REFUSE)
    PASSAGE_EN_INSTRUCTION = (
        "dossierPasserEnInstruction",
        Dossier.TraitementEvent.PASSE_EN_INSTRUCTION,
    )
    RETOUR_EN_INSTRUCTION = (
        "dossierRepasserEnInstruction",
        Dossier.TraitementEvent.REPASSE_EN_INSTRUCTION,
    )
    ANNOTATIONS = ("dossierModifierAnnotations", None)

    def __init__(self, field_name: str, event_name: str | None):
        # Enum unpacks each member's tuple into these arguments.
        # Eg. Mutation.ACCEPT.field_name == "dossierAccepter"
        self.field_name = field_name
        self.event_name = event_name


class DsService:
    def __init__(self):
        self.mutator = DsMutator()

    # Status

    def passer_en_instruction(self, dossier: Dossier, user: Collegue) -> None:
        results = self.mutator.dossier_passer_en_instruction(
            dossier.ds_id, self._get_instructeur_id(user)
        )
        self._sync_from_dn(
            results,
            dossier,
            user,
            Mutation.PASSAGE_EN_INSTRUCTION,
            ProjetAction.TYPE_PASSAGE_EN_INSTRUCTION,
        )

    def repasser_en_instruction(
        self, dossier: Dossier, user: Collegue, enveloppe_projet=None
    ) -> None:
        """`enveloppe_projet` is the one whose change in Turgot sends the dossier
        back to instruction: it takes the DN date of this return before the sync, so
        that the sync leaves the other enveloppe projets as they are."""
        results = self.mutator.dossier_repasser_en_instruction(
            dossier.ds_id, self._get_instructeur_id(user)
        )
        self._sync_from_dn(
            results,
            dossier,
            user,
            Mutation.RETOUR_EN_INSTRUCTION,
            ProjetAction.TYPE_RETOUR_EN_INSTRUCTION,
            enveloppe_projet=enveloppe_projet,
        )

    def accepter(
        self,
        dossier: Dossier,
        user: Collegue,
        document: UploadedFile | None = None,
        motivation: str = "",
    ) -> None:
        results = self.mutator.dossier_accepter(
            dossier.ds_id,
            self._get_instructeur_id(user),
            motivation=motivation,
            document=document,
        )
        self._sync_from_dn(
            results,
            dossier,
            user,
            Mutation.ACCEPT,
            ProjetAction.TYPE_NOTIFIED,
            document=document,
            motivation=motivation,
        )

    def classer_sans_suite(
        self,
        dossier: Dossier,
        user: Collegue,
        motivation: str,
        document: UploadedFile | None = None,
    ) -> None:
        results = self.mutator.dossier_classer_sans_suite(
            dossier.ds_id,
            self._get_instructeur_id(user),
            motivation=motivation,
            document=document,
        )
        self._sync_from_dn(
            results,
            dossier,
            user,
            Mutation.DISMISS,
            ProjetAction.TYPE_NOTIFIED,
            document=document,
            motivation=motivation,
        )

    def refuser(
        self,
        dossier: Dossier,
        user: Collegue,
        motivation: str,
        document: UploadedFile | None = None,
    ) -> None:
        results = self.mutator.dossier_refuser(
            dossier.ds_id,
            self._get_instructeur_id(user),
            motivation=motivation,
            document=document,
        )
        self._sync_from_dn(
            results,
            dossier,
            user,
            Mutation.REFUSE,
            ProjetAction.TYPE_NOTIFIED,
            document=document,
            motivation=motivation,
        )

    def _sync_from_dn(
        self,
        results: dict,
        dossier: Dossier,
        user: Collegue,
        mutation: Mutation,
        action_type: str,
        document: UploadedFile | None = None,
        motivation: str = "",
        enveloppe_projet=None,
    ) -> None:
        # Imported here because the importer reaches gsl.projet.models, which reaches
        # back to this module.
        from dn.sync.importer.dossier import (
            refresh_dossier_from_saved_data,
        )

        self._check_results(results, dossier, user, mutation, value=motivation or None)

        dossier_data = self._get_dossier_data(results, mutation)
        dossier.update_data(dossier_data)
        if enveloppe_projet is not None:
            # Before the refresh, which reopens the enveloppe projets unless Turgot
            # triggered the return to instruction.
            enveloppe_projet.date_changement_statut = datetime.fromisoformat(
                dossier_data["datePassageEnInstruction"]
            )
            enveloppe_projet.save(update_fields=["date_changement_statut"])
        # Before the refresh, which creates the very same action from the DN traitement
        # and would credit DN rather than the agent who triggered it.
        self._create_projet_action_for_mutation(
            dossier,
            user,
            mutation,
            action_type,
            dossier_data,
            document=document,
            motivation=motivation,
        )
        refresh_dossier_from_saved_data(dossier)

    def _create_projet_action_for_mutation(
        self,
        dossier: Dossier,
        user: Collegue,
        mutation: Mutation,
        action_type: str,
        dossier_data: dict,
        document: UploadedFile | None = None,
        motivation: str = "",
    ) -> None:
        """Met à jour `dossier.ds_date_traitement` et crée le ProjetAction
        (source Turgot) correspondant à la mutation DN (notification,
        passage ou retour en instruction)."""
        from gsl.projet.models import Projet

        date_traitement = dossier_data.get("dateTraitement")
        if date_traitement:
            dossier.ds_date_traitement = datetime.fromisoformat(date_traitement)
            dossier.save()

        traitements = dossier_data.get("traitements") or []
        traitement = most_recent_traitement(traitements, mutation.event_name)
        traitement_id = traitement["id"] if traitement else None

        try:
            projet = dossier.projet
        except Projet.DoesNotExist:
            return

        created_at = (
            datetime.fromisoformat(traitement["dateTraitement"])
            if traitement and traitement.get("dateTraitement")
            else timezone.now()
        )

        action = ProjetAction(
            projet=projet,
            action_type=action_type,
            actor=user,
            source=ProjetAction.SOURCE_TURGOT,
            source_id=traitement_id or "",
            details=motivation,
            created_at=created_at,
        )
        if document:
            document.seek(0)
            action.document.save(document.name, document, save=False)
        action.save()

    def _get_dossier_data(self, results: dict, mutation: Mutation) -> dict:
        """Extrait le sous-objet `dossier` de la réponse d'une mutation DN
        (cf `ds_mutations.gql`), ou `{}` s'il est absent."""
        return results.get("data", {}).get(mutation.field_name, {}).get("dossier") or {}

    # Annotations

    def update_ds_annotations_for_one_dotation(
        self,
        dossier: Dossier,
        user: Collegue,
        dotations_to_be_checked: list[Dotation],
        annotations_dotation_to_update: Dotation | None = None,
        assiette: float | None = None,
        montant: float | None = None,
        taux: float | None = None,
        ej: str = "",
    ):
        if annotations_dotation_to_update is None:
            if assiette is not None or montant is not None or taux is not None or ej:
                raise ValueError(
                    "annotations_dotation_to_update must be provided if assiette, montant, taux or ej are provided"
                )

        annotations = [
            {
                "id": self._get_ds_field_id(dossier, "annotations_dotation"),
                "value": {"multipleDropDownList": dotations_to_be_checked},
            }
        ]

        if annotations_dotation_to_update:
            suffix = (
                "dsil" if annotations_dotation_to_update == Dotation.DSIL else "detr"
            )

            if assiette is not None:
                annotations.append(
                    {
                        "id": self._get_ds_field_id(
                            dossier, f"annotations_assiette_{suffix}"
                        ),
                        "value": {"decimalNumber": assiette},
                    }
                )
            if montant is not None:
                annotations.append(
                    {
                        "id": self._get_ds_field_id(
                            dossier, f"annotations_montant_accorde_{suffix}"
                        ),
                        "value": {"decimalNumber": montant},
                    }
                )
            if taux is not None:
                annotations.append(
                    {
                        "id": self._get_ds_field_id(
                            dossier, f"annotations_taux_{suffix}"
                        ),
                        "value": {"decimalNumber": round(taux, 3)},
                    }
                )
            if ej:
                ds_field = self._get_ds_field(dossier, f"annotations_ej_{suffix}")
                annotations.append(
                    {
                        "id": ds_field.ds_field_id,
                        # A formatted champ on DN, not a text one.
                        "value": {
                            self._annotation_value_key(ds_field.ds_field_type): ej
                        },
                    }
                )

        results = self.mutator.dossier_modifier_annotations(
            dossier.ds_id, user.ds_id, annotations
        )
        self._check_results(
            results, dossier, user, Mutation.ANNOTATIONS, value=annotations
        )
        self._update_updated_at_from_multiple_annotations(dossier, results)
        return results

    def update_annotations(
        self,
        dossier: Dossier,
        user: Collegue,
        annotations: dict[str, bool | str],
    ):
        ds_annotations = []
        for annotation_key, value in annotations.items():
            ds_field = self._get_ds_field(dossier, annotation_key)
            # DN only accepts the value under the key of the champ type.
            value_key = self._annotation_value_key(ds_field.ds_field_type)
            ds_annotations.append(
                {
                    "id": ds_field.ds_field_id,
                    "value": {
                        value_key: bool(value)
                        if value_key in ("checkbox", "yesNo")
                        else value
                    },
                }
            )
        results = self.mutator.dossier_modifier_annotations(
            dossier.ds_id, user.ds_id, ds_annotations
        )
        self._check_results(
            results, dossier, user, Mutation.ANNOTATIONS, value=ds_annotations
        )
        self._update_updated_at_from_multiple_annotations(dossier, results)
        return results

    # Private

    def _update_updated_at_from_multiple_annotations(
        self, dossier: Dossier, results: dict
    ):
        most_recent_updated_at = None
        annotations = (
            results.get("data", {})
            .get("dossierModifierAnnotations", {})
            .get("annotations", [])
        )
        for annotation in annotations:
            updated_at = datetime.fromisoformat(annotation.get("updatedAt"))
            if updated_at and (
                most_recent_updated_at is None or updated_at > most_recent_updated_at
            ):
                most_recent_updated_at = updated_at

        if most_recent_updated_at:
            dossier.ds_date_derniere_modification = most_recent_updated_at
            dossier.save()

    def _get_instructeur_id(self, user: Collegue) -> str:
        instructeur_id = user.ds_id
        if bool(instructeur_id):
            return str(instructeur_id)

        raise InstructeurUnknown(extra={"user_id": user.id})

    def _annotation_value_key(self, ds_field_type: str) -> str:
        """The key of an annotation value for its DN champ type, e.g.
        "FormattedChampDescriptor" -> "formatted", "YesNoChampDescriptor" -> "yesNo"."""
        champ_type = ds_field_type.removesuffix("ChampDescriptor")
        return champ_type[:1].lower() + champ_type[1:]

    def _get_ds_field_id(self, dossier: Dossier, field: str) -> str:
        return self._get_ds_field(dossier, field).ds_field_id

    def _get_ds_field(self, dossier: Dossier, field: str) -> FieldMapping:
        try:
            return FieldMapping.actives.get(
                demarche=dossier.ds_demarche_id, django_field=field
            )

        except FieldMapping.DoesNotExist:
            field_name = field
            try:
                field_name = Dossier._meta.get_field(field).verbose_name
            except FieldDoesNotExist:
                pass

            raise FieldError(
                f'Le champ "{field_name}" n\'existe pas dans la démarche {dossier.ds_demarche_number}.',
                extra={
                    "field_name": field_name,
                    "demarche_ds_number": dossier.ds_demarche_number,
                    "dossier_ds_number": dossier.ds_number,
                },
            )

    def _check_results(
        self,
        results: dict,
        dossier: Dossier,
        user: Collegue,
        mutation: Mutation,
        value: float | bool | str | None = None,
    ) -> None:
        mutation_key = mutation.field_name
        data = results.get("data")

        # DN reports a refusal either at the top level or inside the mutation payload.
        if data is None or (mutation_key in data and data.get(mutation_key) is None):
            errors = results.get("errors")
        else:
            mutation_data = data.get(mutation_key)
            errors = mutation_data.get("errors") if mutation_data else None

        if not errors:
            return

        messages = [error["message"] for error in errors]
        if "L’instructeur n’a pas les droits d’accès à ce dossier" in messages:
            raise UserRightsError(
                extra={
                    "dossier_ds_number": dossier.ds_number,
                    "user_id": user.id,
                }
            )

        raise DsServiceException(
            self._transform_message(messages),
            log_message="Error in DN mutation",
            extra={
                "dossier_ds_number": dossier.ds_number,
                "user_id": user.id,
                "mutation_key": mutation_key,
                "value": value,
                "error": messages,
            },
        )

    def _transform_message(self, messages: List[str]) -> str:
        new_messages = []
        for message in messages:
            if message == "Le dossier est déjà en\xa0construction":
                new_messages.append(
                    "Le dossier est en construction sur Démarche Numérique."
                )
            elif message == "An object of type Dossier was hidden due to permissions":
                new_messages.append("Vous n'avez pas accès à ce dossier.")
            else:
                new_messages.append(message)

        return ". ".join(new_messages)
