"""The dossier goes back to instruction on DN: only a return triggered on DN reopens
the enveloppe projets, one triggered from Turgot leaves the others as they are."""

from contextlib import contextmanager
from datetime import UTC, datetime
from unittest import mock

import pytest
from freezegun import freeze_time

from dn.sync.models import Dossier, Dotation
from dn.sync.services import DsService
from dn.sync.tests.factories import ProfileFactory
from gsl.core.tests.factories import CollegueFactory
from gsl.historique.models import ProjetAction
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)

from ....constants import ProjetStatus
from ....forms import EnveloppeProjetCreateForm
from ....models import EnveloppeProjet
from ....services.enveloppe_projet_services import EnveloppeProjetService
from ...factories import EnveloppeProjetFactory, ProjetFactory

pytestmark = pytest.mark.django_db

synchroniser = EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet

DATE_TRAITEMENT = datetime(2026, 6, 10, tzinfo=UTC)
DATE_RETOUR_EN_INSTRUCTION = "2026-11-26T10:00:00+01:00"

AUTRE_DOTATION = pytest.mark.parametrize(
    "status, date_programmation, notified_at",
    (
        (
            ProjetStatus.ACCEPTED,
            datetime(2026, 6, 1, tzinfo=UTC),
            DATE_TRAITEMENT,
        ),
        (
            ProjetStatus.REFUSED,
            datetime(2026, 6, 1, tzinfo=UTC),
            DATE_TRAITEMENT,
        ),
        # Programmed after the notification of the dossier, so not notified.
        (ProjetStatus.REFUSED, datetime(2026, 6, 20, tzinfo=UTC), None),
        (ProjetStatus.PROCESSING, None, None),
    ),
    ids=(
        "acceptee_notifiee",
        "refusee_notifiee",
        "programmee_non_notifiee",
        "en_traitement",
    ),
)


@AUTRE_DOTATION
@freeze_time("2026-11-26 08:59:00")
@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_retour_en_traitement_depuis_turgot_keeps_the_other_dotation(
    _mock_update_ds, status, date_programmation, notified_at
):
    projet, detr, dsil = _projet_notifie_sur_dn(
        Dossier.State.ACCEPTE, status, date_programmation, notified_at
    )

    with _dn_repasse_le_dossier_en_instruction():
        detr.set_back_status_to_processing(CollegueFactory(ds_profile=ProfileFactory()))

    projet.dossier_ds.refresh_from_db()
    assert projet.dossier_ds.ds_state == Dossier.State.EN_INSTRUCTION
    assert projet.dossier_ds.is_retour_en_instruction

    nouvelle_detr = _courante(projet, Dotation.DETR)
    assert nouvelle_detr.status == ProjetStatus.PROCESSING
    # The Turgot change predates DN, which dates the return to instruction.
    assert nouvelle_detr.date_changement_statut == datetime.fromisoformat(
        DATE_RETOUR_EN_INSTRUCTION
    )
    assert projet.is_retour_en_instruction_triggered_by_turgot

    assert _courante(projet, Dotation.DSIL) == dsil
    dsil.refresh_from_db()
    assert dsil.status == status
    assert dsil.date_programmation == date_programmation
    assert dsil.notified_at == notified_at


@freeze_time("2026-11-26 08:59:00")
def test_ajout_de_dotation_depuis_turgot_keeps_the_notified_dotation():
    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.ACCEPTE,
        dossier_ds__ds_date_traitement=DATE_TRAITEMENT,
        dossier_ds__ds_date_passage_en_instruction=datetime(2026, 5, 1, tzinfo=UTC),
    )
    detr = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(
            perimetre=projet.perimetre, annee=2026
        ).delegation_root,
        status=ProjetStatus.ACCEPTED,
        date_programmation=datetime(2026, 6, 1, tzinfo=UTC),
        notified_at=DATE_TRAITEMENT,
    )
    DsilEnveloppeFactory(perimetre=projet.perimetre, annee=2026)
    form = EnveloppeProjetCreateForm(
        data={"annee": 2026, "assiette": "40000"},
        projet=projet,
        dotation=Dotation.DSIL,
        annee=2026,
        user=CollegueFactory(ds_profile=ProfileFactory()),
    )
    assert form.is_valid(), form.errors

    with _dn_repasse_le_dossier_en_instruction():
        form.save()

    assert projet.is_retour_en_instruction_triggered_by_turgot
    assert _courante(projet, Dotation.DSIL).status == ProjetStatus.PROCESSING
    assert _courante(projet, Dotation.DETR) == detr
    detr.refresh_from_db()
    assert detr.status == ProjetStatus.ACCEPTED
    assert detr.notified_at == DATE_TRAITEMENT


@AUTRE_DOTATION
@freeze_time("2026-11-27")
def test_retour_en_instruction_depuis_dn_reopens_every_programmed_dotation(
    status, date_programmation, notified_at
):
    projet, detr, dsil = _projet_notifie_sur_dn(
        Dossier.State.EN_INSTRUCTION, status, date_programmation, notified_at
    )
    projet.dossier_ds.ds_date_passage_en_instruction = datetime.fromisoformat(
        DATE_RETOUR_EN_INSTRUCTION
    )
    projet.dossier_ds.save()
    assert not projet.is_retour_en_instruction_triggered_by_turgot

    synchroniser(projet)

    for ancienne in (detr, dsil):
        courante = _courante(projet, ancienne.dotation)
        assert courante.status == ProjetStatus.PROCESSING
        assert courante.notified_at is None
        assert courante.date_programmation is None
        # A programmed one is replaced, and kept as history.
        assert (courante != ancienne) is (ancienne.status in ProjetStatus.FINAL)


@pytest.mark.parametrize("status", ProjetStatus.NEGATIVE)
@freeze_time("2027-01-15")
def test_retour_en_instruction_depuis_dn_after_its_campagne_reports_the_dotation(
    status,
):
    projet, _detr, dsil = _projet_notifie_sur_dn(
        Dossier.State.EN_INSTRUCTION,
        status,
        datetime(2026, 6, 1, tzinfo=UTC),
        DATE_TRAITEMENT,
    )
    projet.dossier_ds.ds_date_passage_en_instruction = datetime.fromisoformat(
        "2027-01-01T00:30:00+01:00"
    )
    projet.dossier_ds.save()

    synchroniser(projet)

    # The decision of the closed campagne is kept as it is.
    dsil.refresh_from_db()
    assert dsil.is_courant
    assert dsil.status == status
    assert dsil.enveloppe.annee == 2026
    assert dsil.notified_at == DATE_TRAITEMENT

    reportee = EnveloppeProjet.objects.get(
        projet=projet, enveloppe__dotation=Dotation.DSIL, enveloppe__annee=2027
    )
    assert reportee.status == ProjetStatus.PROCESSING
    assert reportee.assiette == dsil.assiette
    action = ProjetAction.objects.get(
        projet=projet, action_type=ProjetAction.TYPE_REPORT
    )
    assert action.source == ProjetAction.SOURCE_DN
    assert action.actor is None
    assert action.dotation == Dotation.DSIL
    assert action.details == "2026"

    # A later sync does not report it again.
    synchroniser(projet)
    assert (
        EnveloppeProjet.objects.filter(
            projet=projet, enveloppe__dotation=Dotation.DSIL
        ).count()
        == 2
    )


@freeze_time("2027-01-15")
def test_retour_en_instruction_depuis_dn_after_its_campagne_reopens_an_accepted_dotation():
    projet, detr, _dsil = _projet_notifie_sur_dn(
        Dossier.State.EN_INSTRUCTION,
        ProjetStatus.ACCEPTED,
        datetime(2026, 6, 1, tzinfo=UTC),
        DATE_TRAITEMENT,
    )
    projet.dossier_ds.ds_date_passage_en_instruction = datetime(2027, 1, 10, tzinfo=UTC)
    projet.dossier_ds.save()

    synchroniser(projet)

    courante = _courante(projet, Dotation.DETR)
    assert courante != detr
    assert courante.status == ProjetStatus.PROCESSING
    assert courante.enveloppe.annee == 2026
    assert not ProjetAction.objects.filter(
        projet=projet, action_type=ProjetAction.TYPE_REPORT
    ).exists()


@freeze_time("2027-01-15")
def test_retour_en_instruction_depuis_dn_on_31_december_reopens_the_dotation():
    """The 31st of December still belongs to its campagne."""
    projet, _detr, dsil = _projet_notifie_sur_dn(
        Dossier.State.EN_INSTRUCTION,
        ProjetStatus.REFUSED,
        datetime(2026, 6, 1, tzinfo=UTC),
        DATE_TRAITEMENT,
    )
    projet.dossier_ds.ds_date_passage_en_instruction = datetime.fromisoformat(
        "2026-12-31T23:30:00+01:00"
    )
    projet.dossier_ds.save()

    synchroniser(projet)

    courante = _courante(projet, Dotation.DSIL)
    assert courante != dsil
    assert courante.status == ProjetStatus.PROCESSING
    assert courante.enveloppe.annee == 2026


# -- helpers --


def _projet_notifie_sur_dn(ds_state, dsil_status, dsil_programmee_le, dsil_notifiee_le):
    """A dossier treated on DN, whose DETR was accepted and notified. Every status
    change happened before the treatment, or just after for a dotation programmed
    once the dossier was notified."""
    projet = ProjetFactory(
        dossier_ds__ds_state=ds_state,
        dossier_ds__ds_date_traitement=DATE_TRAITEMENT,
        dossier_ds__ds_date_passage_en_instruction=datetime(2026, 5, 1, tzinfo=UTC),
    )
    detr = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(
            perimetre=projet.perimetre, annee=2026
        ).delegation_root,
        status=ProjetStatus.ACCEPTED,
        date_programmation=datetime(2026, 6, 1, tzinfo=UTC),
        date_changement_statut=datetime(2026, 6, 1, tzinfo=UTC),
        notified_at=DATE_TRAITEMENT,
    )
    dsil = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DsilEnveloppeFactory(
            perimetre=projet.perimetre, annee=2026
        ).delegation_root,
        status=dsil_status,
        date_programmation=dsil_programmee_le,
        date_changement_statut=dsil_programmee_le or datetime(2026, 3, 1, tzinfo=UTC),
        notified_at=dsil_notifiee_le,
    )
    return projet, detr, dsil


@contextmanager
def _dn_repasse_le_dossier_en_instruction():
    """DN answers the mutation with its own date of return to instruction. The refresh
    of the dossier from this answer is reduced to what matters here: its state, its
    date, and the sync of the enveloppe projets."""
    results = {
        "data": {
            "dossierRepasserEnInstruction": {
                "dossier": {
                    "state": "en_instruction",
                    "datePassageEnInstruction": DATE_RETOUR_EN_INSTRUCTION,
                    "traitements": [],
                }
            }
        }
    }

    def refresh(dossier):
        dossier.ds_state = Dossier.State.EN_INSTRUCTION
        dossier.ds_date_passage_en_instruction = datetime.fromisoformat(
            dossier.data.raw_data["datePassageEnInstruction"]
        )
        dossier.save()
        synchroniser(dossier.projet)

    with (
        mock.patch(
            "dn.sync.ds_client.DsMutator.dossier_repasser_en_instruction",
            return_value=results,
        ),
        mock.patch("dn.sync.services.DsService._check_results"),
        mock.patch(
            "dn.sync.importer.dossier.refresh_dossier_from_saved_data",
            side_effect=refresh,
        ),
    ):
        yield


def _courante(projet, dotation) -> EnveloppeProjet:
    return EnveloppeProjet.objects.get(projet=projet, enveloppe__dotation=dotation)
