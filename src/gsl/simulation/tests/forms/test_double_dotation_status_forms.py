"""
Tests for double dotation status changes.

These tests verify that when a project has both DETR and DSIL dotations,
status changes work correctly for each dotation independently. Notification
to DN is now a separate step (see gsl_notification tests), so even when all
dotations resolve to refused/dismissed, the status-change form must not
touch DN nor set ``projet.notified_at``.
"""

from typing import cast
from unittest import mock

import pytest

from dn.sync.models import Dotation
from gsl.core.campagne import get_campagne
from gsl.core.models import Collegue
from gsl.core.tests.factories import CollegueFactory
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)
from gsl.projet.constants import ProjetStatus
from gsl.projet.tests.factories import EnveloppeProjetFactory, ProjetFactory

from ...forms import SimulationProjetStatusForm
from ...models import SimulationProjet
from ..factories import SimulationFactory, SimulationProjetFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def user() -> Collegue:
    return cast(Collegue, CollegueFactory())


@pytest.fixture
def double_enveloppe_projet_detr_dsil():
    """Create a projet with both DETR and DSIL dotations in PROCESSING state."""
    projet = ProjetFactory()
    detr_dotation = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DETR,
        status=ProjetStatus.PROCESSING,
        assiette=10_000,
    )
    dsil_dotation = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DSIL,
        status=ProjetStatus.PROCESSING,
        assiette=15_000,
    )
    return {
        "projet": projet,
        "detr_dotation": detr_dotation,
        "dsil_dotation": dsil_dotation,
    }


class TestRefuseOneDoubleDotation:
    """Refusing one dotation never notifies DN at status-change time."""

    def test_refuse_detr_when_dsil_processing(
        self, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_simulation = SimulationFactory(enveloppe=detr_enveloppe)
        detr_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=detr_dotation,
            simulation=detr_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=5_000,
        )

        form = SimulationProjetStatusForm(
            instance=detr_simulation_projet, status=SimulationProjet.STATUS_REFUSED
        )
        form.save(user)

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.REFUSED
        assert dsil_dotation.status == ProjetStatus.PROCESSING
        assert projet.status_for(get_campagne()) == ProjetStatus.PROCESSING
        assert not projet.all_dotations_are_notified

    def test_refuse_detr_when_dsil_already_refused(
        self, double_enveloppe_projet_detr_dsil, user
    ):
        """Even when both dotations end up refused, no DS push at status time."""
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        dsil_dotation.refuse(enveloppe=DsilEnveloppeFactory(perimetre=projet.perimetre))
        dsil_dotation.save()

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_simulation = SimulationFactory(enveloppe=detr_enveloppe)
        detr_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=detr_dotation,
            simulation=detr_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=5_000,
        )

        with mock.patch(
            "dn.sync.ds_client.DsMutator.dossier_refuser"
        ) as mock_ds_refuser:
            form = SimulationProjetStatusForm(
                instance=detr_simulation_projet,
                status=SimulationProjet.STATUS_REFUSED,
            )
            form.save(user)
            mock_ds_refuser.assert_not_called()

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.REFUSED
        assert dsil_dotation.status == ProjetStatus.REFUSED
        assert projet.status_for(get_campagne()) == ProjetStatus.REFUSED
        assert not projet.all_dotations_are_notified

    def test_refuse_detr_when_dsil_accepted(
        self, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        dsil_dotation.accept_without_ds_update(
            montant=7_500, enveloppe=DsilEnveloppeFactory(perimetre=projet.perimetre)
        )
        dsil_dotation.save()

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_simulation = SimulationFactory(enveloppe=detr_enveloppe)
        detr_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=detr_dotation,
            simulation=detr_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=5_000,
        )

        form = SimulationProjetStatusForm(
            instance=detr_simulation_projet, status=SimulationProjet.STATUS_REFUSED
        )
        form.save(user)

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.REFUSED
        assert dsil_dotation.status == ProjetStatus.ACCEPTED
        assert projet.status_for(get_campagne()) == ProjetStatus.ACCEPTED
        assert not projet.all_dotations_are_notified


class TestDismissOneDoubleDotation:
    """Dismissing one dotation never notifies DN at status-change time."""

    def test_dismiss_dsil_when_detr_processing(
        self, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        dsil_enveloppe = DsilEnveloppeFactory(perimetre=projet.perimetre)
        dsil_simulation = SimulationFactory(enveloppe=dsil_enveloppe)
        dsil_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=dsil_dotation,
            simulation=dsil_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=7_500,
        )

        form = SimulationProjetStatusForm(
            instance=dsil_simulation_projet, status=SimulationProjet.STATUS_DISMISSED
        )
        form.save(user)

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.PROCESSING
        assert dsil_dotation.status == ProjetStatus.DISMISSED
        assert projet.status_for(get_campagne()) == ProjetStatus.PROCESSING
        assert not projet.all_dotations_are_notified

    def test_dismiss_dsil_when_detr_dismissed(
        self, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_dotation.dismiss(enveloppe=detr_enveloppe)
        detr_dotation.save()

        dsil_enveloppe = DsilEnveloppeFactory(perimetre=projet.perimetre)
        dsil_simulation = SimulationFactory(enveloppe=dsil_enveloppe)
        dsil_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=dsil_dotation,
            simulation=dsil_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=7_500,
        )

        with mock.patch(
            "dn.sync.services.DsService.classer_sans_suite"
        ) as mock_ds_dismiss:
            form = SimulationProjetStatusForm(
                instance=dsil_simulation_projet,
                status=SimulationProjet.STATUS_DISMISSED,
            )
            form.save(user)
            mock_ds_dismiss.assert_not_called()

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.DISMISSED
        assert dsil_dotation.status == ProjetStatus.DISMISSED
        assert projet.status_for(get_campagne()) == ProjetStatus.DISMISSED
        assert not projet.all_dotations_are_notified

    def test_dismiss_dsil_when_detr_refused(
        self, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_dotation.refuse(enveloppe=detr_enveloppe)
        detr_dotation.save()

        dsil_enveloppe = DsilEnveloppeFactory(perimetre=projet.perimetre)
        dsil_simulation = SimulationFactory(enveloppe=dsil_enveloppe)
        dsil_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=dsil_dotation,
            simulation=dsil_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=7_500,
        )

        with mock.patch(
            "dn.sync.services.DsService.classer_sans_suite"
        ) as mock_ds_dismiss:
            form = SimulationProjetStatusForm(
                instance=dsil_simulation_projet,
                status=SimulationProjet.STATUS_DISMISSED,
            )
            form.save(user)
            mock_ds_dismiss.assert_not_called()

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.REFUSED
        assert dsil_dotation.status == ProjetStatus.DISMISSED
        assert projet.status_for(get_campagne()) == ProjetStatus.DISMISSED
        assert not projet.all_dotations_are_notified


class TestAcceptOneDoubleDotation:
    """Accepting still updates DS annotations because that's a per-dotation push,
    not the applicant-facing notification."""

    @mock.patch("dn.sync.services.DsService.update_ds_annotations_for_one_dotation")
    def test_accept_detr_leaves_dsil_processing(
        self, mock_ds_update, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_simulation = SimulationFactory(enveloppe=detr_enveloppe)
        detr_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=detr_dotation,
            simulation=detr_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=5_000,
        )

        form = SimulationProjetStatusForm(
            instance=detr_simulation_projet, status=SimulationProjet.STATUS_ACCEPTED
        )
        form.save(user)

        mock_ds_update.assert_called_once_with(
            dossier=projet.dossier_ds,
            user=user,
            dotations_to_be_checked=[Dotation.DETR],
            annotations_dotation_to_update=Dotation.DETR,
            assiette=detr_dotation.assiette,
            montant=detr_simulation_projet.montant,
            taux=detr_simulation_projet.taux,
            ej="",
        )

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.ACCEPTED
        assert dsil_dotation.status == ProjetStatus.PROCESSING
        assert projet.status_for(get_campagne()) == ProjetStatus.PROCESSING

        assert detr_dotation.is_programmee
        assert not dsil_dotation.is_programmee

    @mock.patch("dn.sync.services.DsService.update_ds_annotations_for_one_dotation")
    def test_accept_both_dotations_separately(
        self, mock_ds_update, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_simulation = SimulationFactory(enveloppe=detr_enveloppe)
        detr_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=detr_dotation,
            simulation=detr_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=5_000,
        )

        dsil_enveloppe = DsilEnveloppeFactory(perimetre=projet.perimetre)
        dsil_simulation = SimulationFactory(enveloppe=dsil_enveloppe)
        dsil_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=dsil_dotation,
            simulation=dsil_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=7_500,
        )

        form_detr = SimulationProjetStatusForm(
            instance=detr_simulation_projet, status=SimulationProjet.STATUS_ACCEPTED
        )
        form_detr.save(user)

        projet.refresh_from_db()
        assert projet.status_for(get_campagne()) == ProjetStatus.PROCESSING

        form_dsil = SimulationProjetStatusForm(
            instance=dsil_simulation_projet, status=SimulationProjet.STATUS_ACCEPTED
        )
        form_dsil.save(user)

        assert mock_ds_update.call_count == 2

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.ACCEPTED
        assert dsil_dotation.status == ProjetStatus.ACCEPTED
        assert projet.status_for(get_campagne()) == ProjetStatus.ACCEPTED

        assert detr_dotation.is_programmee
        assert dsil_dotation.is_programmee

    @mock.patch("dn.sync.services.DsService.update_ds_annotations_for_one_dotation")
    def test_accept_detr_when_dsil_refused_projet_becomes_accepted(
        self, mock_ds_update, double_enveloppe_projet_detr_dsil, user
    ):
        detr_dotation = double_enveloppe_projet_detr_dsil["detr_dotation"]
        dsil_dotation = double_enveloppe_projet_detr_dsil["dsil_dotation"]
        projet = double_enveloppe_projet_detr_dsil["projet"]

        dsil_dotation.refuse(enveloppe=DsilEnveloppeFactory(perimetre=projet.perimetre))
        dsil_dotation.save()

        detr_enveloppe = DetrEnveloppeFactory(perimetre=projet.perimetre)
        detr_simulation = SimulationFactory(enveloppe=detr_enveloppe)
        detr_simulation_projet = SimulationProjetFactory(
            enveloppe_projet=detr_dotation,
            simulation=detr_simulation,
            status=SimulationProjet.STATUS_PROCESSING,
            montant=5_000,
        )

        form = SimulationProjetStatusForm(
            instance=detr_simulation_projet, status=SimulationProjet.STATUS_ACCEPTED
        )
        form.save(user)

        detr_dotation.refresh_from_db()
        dsil_dotation.refresh_from_db()
        projet.refresh_from_db()

        assert detr_dotation.status == ProjetStatus.ACCEPTED
        assert dsil_dotation.status == ProjetStatus.REFUSED
        assert projet.status_for(get_campagne()) == ProjetStatus.ACCEPTED


# Silence unused-import warnings for the factory used only in fixtures above.
_ = EnveloppeProjetFactory
