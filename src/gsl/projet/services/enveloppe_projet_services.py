import logging

from django.db import transaction
from django.utils import timezone

from dn.sync.models import Dossier, Dotation
from gsl.historique.models import ProjetAction
from gsl.simulation.models import SimulationProjet

from ..constants import ProjetStatus
from ..models import EnveloppeProjet, Projet

logger = logging.getLogger(__name__)


class EnveloppeProjetService:
    @classmethod
    @transaction.atomic
    def create_or_update_enveloppe_projet_from_projet(cls, projet: Projet) -> None:
        # The closed campagnes are left as they were: DN only drives the most recent.
        existing = {
            ep.dotation: ep
            for ep in projet.enveloppeprojet_set.in_most_recent_campagne()
        }
        is_initialisation = not existing
        dotations = cls._expected_dotations(projet, set(existing))
        accepted_elsewhere = cls._dotations_accepted_on_other_campagnes(
            projet, list(existing.values())
        )

        not_expected = existing.keys() - dotations
        for dotation in not_expected:
            enveloppe_projet = existing[dotation]
            if projet.dossier_ds.ds_state == Dossier.State.ACCEPTE:
                # An accepted dossier only annotates its accepted dotations: keep the others' refusal.
                if enveloppe_projet.status in ProjetStatus.NEGATIVE:
                    continue
                if enveloppe_projet.status == ProjetStatus.ACCEPTED:
                    existing[dotation] = cls._close_from_dn(
                        enveloppe_projet, EnveloppeProjet.refuse
                    )
                    continue
            cls._remove_dotation(existing.pop(dotation))

        # DN annotates the dotations accepted on every campagne: one accepted on a
        # closed campagne is not created again on the most recent.
        to_create = sorted(dotations - existing.keys() - accepted_elsewhere)
        for dotation in to_create:
            existing[dotation] = EnveloppeProjet.objects.create_for(
                projet,
                projet.root_enveloppe(dotation, projet.dossier_ds.annee_de_campagne),
            )
            if not is_initialisation:
                ProjetAction.objects.create(
                    projet=projet,
                    action_type=ProjetAction.TYPE_DOTATION_ADDED,
                    actor=None,
                    source=ProjetAction.SOURCE_DN,
                    dotation=dotation,
                )

        cls._apply_dossier_state(
            projet, list(existing.values()), dotations, accepted_elsewhere
        )

        # We changed the courant EnveloppeProjets, make sure to fetch the latest
        # (without using the cached enveloppeprojet_set)
        for enveloppe_projet in EnveloppeProjet.objects.filter(
            projet=projet
        ).in_most_recent_campagne():
            enveloppe_projet.update_assiette_from_dn()
            enveloppe_projet.update_ej_from_dn()
            SimulationProjet.objects.reset_for_enveloppe_projet(enveloppe_projet)

        cls._update_notified_at(projet)

    # private

    ## -------------------------- Dotations --------------------------

    @classmethod
    def _dotations_accepted_on_other_campagnes(
        cls, projet: Projet, enveloppe_projets: list[EnveloppeProjet]
    ) -> set[Dotation]:
        return set(
            EnveloppeProjet.objects.filter(projet=projet, status=ProjetStatus.ACCEPTED)
            .exclude(pk__in=[ep.pk for ep in enveloppe_projets])
            .values_list("enveloppe__dotation", flat=True)
        )

    @classmethod
    def _expected_dotations(
        cls, projet: Projet, existing: set[Dotation]
    ) -> set[Dotation]:
        dossier = projet.dossier_ds
        if dossier.ds_state == Dossier.State.ACCEPTE:
            if dossier.dotations_annotees:
                return set(dossier.dotations_annotees)
            logger.warning(
                "No dotations found in annotations_dotation for accepted dossier",
                extra={
                    "dossier_ds_number": dossier.ds_number,
                    "projet": projet.pk,
                    "value": dossier.annotations_dotation,
                    "field": "annotations_dotation",
                },
            )
            return existing or set(dossier.dotations_demande)

        if not existing or (
            dossier.ds_state == Dossier.State.EN_CONSTRUCTION
            and not projet.dotations_updated_in_app
        ):
            return set(dossier.dotations_demande)
        return existing

    @classmethod
    def _remove_dotation(cls, enveloppe_projet: EnveloppeProjet) -> None:
        ProjetAction.objects.create(
            projet=enveloppe_projet.projet,
            action_type=ProjetAction.TYPE_DOTATION_REMOVED,
            actor=None,
            source=ProjetAction.SOURCE_DN,
            dotation=enveloppe_projet.dotation,
        )
        enveloppe_projet.delete()

    ## -------------------------- Status --------------------------

    @classmethod
    def _apply_dossier_state(
        cls,
        projet: Projet,
        enveloppe_projets: list[EnveloppeProjet],
        dotations: set[Dotation],
        accepted_elsewhere: set[Dotation],
    ) -> None:
        dossier = projet.dossier_ds
        if dossier.ds_state == Dossier.State.ACCEPTE:
            cls._apply_accepted_dossier(
                dossier, enveloppe_projets, dotations, accepted_elsewhere
            )

        elif dossier.ds_state == Dossier.State.REFUSE:
            cls._apply_refused_dossier(enveloppe_projets)

        elif dossier.ds_state == Dossier.State.SANS_SUITE:
            cls._apply_sans_suite_dossier(enveloppe_projets)

        elif dossier.ds_state in [
            Dossier.State.EN_CONSTRUCTION,
            Dossier.State.EN_INSTRUCTION,
        ]:
            cls._apply_undecided_dossier(dossier, enveloppe_projets)

        else:
            raise ValueError(f"Invalid dossier status: {dossier.ds_state}")

    @classmethod
    def _apply_accepted_dossier(
        cls,
        dossier: Dossier,
        enveloppe_projets: list[EnveloppeProjet],
        dotations: set[Dotation],
        accepted_elsewhere: set[Dotation],
    ) -> None:
        for enveloppe_projet in enveloppe_projets:
            # The annotation may come from the same dotation accepted on another
            # campagne: it does not overturn a refusal of this one.
            if (
                enveloppe_projet.status in ProjetStatus.NEGATIVE
                and enveloppe_projet.dotation in accepted_elsewhere
            ):
                continue
            # Without annotated dotations, DN says nothing about the ones already
            # decided in Turgot: only the processing ones get accepted.
            if enveloppe_projet.dotation in dotations and (
                dossier.dotations_annotees
                or enveloppe_projet.status == ProjetStatus.PROCESSING
            ):
                cls._accept_from_dn(enveloppe_projet)

    @classmethod
    def _apply_refused_dossier(cls, enveloppe_projets: list[EnveloppeProjet]) -> None:
        cls._close_enveloppe_projets(
            enveloppe_projets,
            EnveloppeProjet.refuse,
            unchanged_statuses=[ProjetStatus.REFUSED],
        )

    @classmethod
    def _apply_sans_suite_dossier(
        cls, enveloppe_projets: list[EnveloppeProjet]
    ) -> None:
        # A dotation already refused stays refused: a sans suite on the dossier does
        # not soften an individual refusal.
        cls._close_enveloppe_projets(
            enveloppe_projets,
            EnveloppeProjet.dismiss,
            unchanged_statuses=ProjetStatus.NEGATIVE,
        )

    @classmethod
    def _apply_undecided_dossier(
        cls, dossier: Dossier, enveloppe_projets: list[EnveloppeProjet]
    ) -> None:
        for enveloppe_projet in enveloppe_projets:
            if enveloppe_projet.status == ProjetStatus.ACCEPTED:
                enveloppe_projet.update_montant_from_dn()
        # Turgot sent the dossier back to instruction for one of its enveloppe
        # projets: the others keep their status.
        if (
            dossier.is_retour_en_instruction
            and not dossier.projet.is_retour_en_instruction_triggered_by_turgot
        ):
            cls._reopen_after_passage_en_instruction(enveloppe_projets)

    @classmethod
    def _close_enveloppe_projets(
        cls,
        enveloppe_projets: list[EnveloppeProjet],
        transition,
        unchanged_statuses: list[str],
    ) -> None:
        for enveloppe_projet in enveloppe_projets:
            if enveloppe_projet.status in unchanged_statuses:
                continue
            cls._close_from_dn(enveloppe_projet, transition)

    @classmethod
    def _reopen_after_passage_en_instruction(
        cls, enveloppe_projets: list[EnveloppeProjet]
    ) -> None:
        for ep in enveloppe_projets:
            if ep.status not in ProjetStatus.FINAL:
                continue
            # Programmed in Turgot after DN reopened the instruction: so Turgot status
            # wins, nothing to undo.
            date_retour = ep.dossier_ds.ds_date_passage_en_instruction
            if ep.date_programmation > date_retour:
                continue
            # Back to instruction once its campagne is over: a refused or dismissed
            # dotation is reported on the next campagne, its decision is kept.
            if (
                ep.status in ProjetStatus.NEGATIVE
                and timezone.localtime(date_retour).year > ep.enveloppe.annee
            ):
                ep.report_without_ds()
                continue
            ep.set_back_status_to_processing_without_ds()

    ## -------------------------- Notification --------------------------

    @classmethod
    def _update_notified_at(cls, projet: Projet) -> None:
        """Notifies the programmed enveloppe projets not notified yet, whatever their
        campagne, at the DN treatment date: the notified ones keep their date."""
        dossier = projet.dossier_ds
        if not dossier.is_treated:
            return

        enveloppe_projets = (
            EnveloppeProjet.objects.filter(projet=projet).programmees().not_notified()
        )
        enveloppe_projets.update(notified_at=dossier.ds_date_traitement)

    ## -------------------------- Transitions --------------------------

    @classmethod
    def _accept_from_dn(cls, enveloppe_projet: EnveloppeProjet) -> EnveloppeProjet:
        # An already accepted dotation is only updated (montant, enveloppe).
        if enveloppe_projet.status != ProjetStatus.ACCEPTED:
            enveloppe_projet = cls._reopened_if_treated(enveloppe_projet)
        enveloppe_projet.accept_from_dn()
        return enveloppe_projet

    @classmethod
    def _close_from_dn(
        cls, enveloppe_projet: EnveloppeProjet, transition
    ) -> EnveloppeProjet:
        enveloppe_projet = cls._reopened_if_treated(enveloppe_projet)
        enveloppe_projet.close_from_dn(transition)
        return enveloppe_projet

    @classmethod
    def _reopened_if_treated(cls, enveloppe_projet: EnveloppeProjet) -> EnveloppeProjet:
        if enveloppe_projet.status not in ProjetStatus.FINAL:
            return enveloppe_projet
        return EnveloppeProjet.objects.supersede(enveloppe_projet)
