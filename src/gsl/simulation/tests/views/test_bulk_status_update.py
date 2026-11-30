from html import unescape
from unittest import mock

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from dn.sync.models import Dotation
from gsl.core.bulk_actions import LAUNCH_TEMPLATE
from gsl.core.models import BulkActionsJob
from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
    CollegueWithDSProfileFactory,
    PerimetreDepartementalFactory,
)
from gsl.programmation.tests.factories import DetrEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.tests.factories import EnveloppeProjetFactory

from ...models import BULK_STATUS_ACTION, SimulationProjet
from ..factories import (
    SimulationFactory,
    SimulationProjetFactory,
    make_detr_simu_projet,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def perimetre_departemental():
    return PerimetreDepartementalFactory()


@pytest.fixture
def detr_enveloppe(perimetre_departemental):
    return DetrEnveloppeFactory(
        perimetre=perimetre_departemental, annee=2025, montant=1_000_000
    )


@pytest.fixture
def simulation(detr_enveloppe):
    return SimulationFactory(enveloppe=detr_enveloppe)


@pytest.fixture
def collegue(perimetre_departemental):
    return CollegueWithDSProfileFactory(perimetre=perimetre_departemental)


@pytest.fixture
def client_with_user_logged(collegue):
    return ClientWithLoggedUserFactory(collegue)


def _make_simu_projet(collegue, simulation, **kwargs):
    return make_detr_simu_projet(collegue.perimetre, simulation, **kwargs)


PREFIX = f"{BULK_STATUS_ACTION}_{Dotation.DETR}"


def _bulk_url():
    return reverse("bulk-action", args=[Dotation.DETR, BULK_STATUS_ACTION])


def _bulk_post(client, data):
    return client.post(_bulk_url(), data=data, headers={"HX-Request": "true"})


def _launch_data(simulation, status, ids):
    return {
        f"{PREFIX}-current_step": "launch",
        "launch-simulation": simulation.pk,
        "launch-target_status": status,
        "launch-ids": ids,
    }


def _bulk_launch(client, simulation, status, ids):
    return _bulk_post(client, _launch_data(simulation, status, ids))


def _bulk_confirm(client):
    return _bulk_post(client, {f"{PREFIX}-current_step": "confirm"})


def _content(response):
    return " ".join(unescape(response.content.decode()).split())


def test_bulk_status_update_marks_all_selected_rows(
    client_with_user_logged, collegue, simulation
):
    sp1 = _make_simu_projet(collegue, simulation)
    sp2 = _make_simu_projet(collegue, simulation)
    sp3 = _make_simu_projet(collegue, simulation)

    _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        f"{sp1.id},{sp2.id},{sp3.id}",
    )
    response = _bulk_confirm(client_with_user_logged)

    assert response.status_code == 200
    job = BulkActionsJob.objects.get()
    assert reverse("bulk-action-progress", args=[job.pk]) in _content(response)
    for sp in (sp1, sp2, sp3):
        sp.refresh_from_db()
        assert sp.status == SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED

    assert list(get_messages(response.wsgi_request)) == []


def test_bulk_status_update_rejects_ids_outside_user_perimeter(
    client_with_user_logged, collegue, simulation
):
    mine = _make_simu_projet(collegue, simulation)

    other_perimetre = PerimetreDepartementalFactory()
    other_enveloppe = DetrEnveloppeFactory(perimetre=other_perimetre, annee=2025)
    other_simulation = SimulationFactory(enveloppe=other_enveloppe)
    other_dotation = EnveloppeProjetFactory(
        status=ProjetStatus.PROCESSING,
        projet__dossier_ds__perimetre=other_perimetre,
        dotation=Dotation.DETR,
        assiette=10_000,
    )
    outside = SimulationProjetFactory(
        enveloppe_projet=other_dotation,
        status=SimulationProjet.STATUS_PROCESSING,
        montant=1000,
        simulation=other_simulation,
    )

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        f"{mine.id},{outside.id}",
    )

    assert response.templates[0].name == LAUNCH_TEMPLATE
    assert response.context["form"].has_error("ids")
    mine.refresh_from_db()
    assert mine.status == SimulationProjet.STATUS_PROCESSING


@pytest.mark.parametrize(
    "target_status",
    [SimulationProjet.STATUS_REFUSED, SimulationProjet.STATUS_DISMISSED],
)
def test_bulk_status_update_to_refused_or_dismissed_commits_directly(
    client_with_user_logged, collegue, simulation, target_status
):
    sp = _make_simu_projet(collegue, simulation)

    _bulk_launch(client_with_user_logged, simulation, target_status, f"{sp.id}")
    response = _bulk_confirm(client_with_user_logged)

    assert response.status_code == 200
    job = BulkActionsJob.objects.get()
    assert reverse("bulk-action-progress", args=[job.pk]) in _content(response)
    sp.refresh_from_db()
    assert sp.status == target_status


@pytest.mark.parametrize(
    "initial_status, target_status",
    [
        (SimulationProjet.STATUS_REFUSED, SimulationProjet.STATUS_DISMISSED),
        (SimulationProjet.STATUS_DISMISSED, SimulationProjet.STATUS_REFUSED),
    ],
)
def test_bulk_status_update_switches_between_refused_and_dismissed(
    client_with_user_logged,
    collegue,
    simulation,
    initial_status,
    target_status,
):
    dotation_status = (
        ProjetStatus.REFUSED
        if initial_status == SimulationProjet.STATUS_REFUSED
        else ProjetStatus.DISMISSED
    )
    sp = _make_simu_projet(
        collegue,
        simulation,
        dotation_status=dotation_status,
        simu_status=initial_status,
    )

    _bulk_launch(client_with_user_logged, simulation, target_status, f"{sp.id}")
    response = _bulk_confirm(client_with_user_logged)

    assert response.status_code == 200
    job = BulkActionsJob.objects.get()
    assert reverse("bulk-action-progress", args=[job.pk]) in _content(response)
    sp.refresh_from_db()
    assert sp.status == target_status


def test_bulk_status_update_rejects_truly_invalid_status(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)

    response = _bulk_launch(
        client_with_user_logged, simulation, "not_a_real_status", f"{sp.id}"
    )

    assert response.templates[0].name == LAUNCH_TEMPLATE
    assert response.context["form"].has_error("target_status")
    sp.refresh_from_db()
    assert sp.status == SimulationProjet.STATUS_PROCESSING


def test_bulk_status_update_to_accepted_returns_confirmation_modal(
    client_with_user_logged, collegue, simulation
):
    sp1 = _make_simu_projet(collegue, simulation)
    sp2 = _make_simu_projet(collegue, simulation)

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp1.id},{sp2.id}",
    )

    assert response.status_code == 200
    assert response.headers.get("HX-Refresh") != "true"
    assert "Vous allez passer 2 projets au statut" in _content(response)
    assert BulkActionsJob.objects.count() == 0
    for sp in (sp1, sp2):
        sp.refresh_from_db()
        assert sp.status == SimulationProjet.STATUS_PROCESSING


def test_bulk_status_update_to_pending_returns_confirmation_modal_if_any_row_is_accepted(
    client_with_user_logged, collegue, simulation
):
    pending = _make_simu_projet(collegue, simulation)
    accepted = _make_simu_projet(
        collegue,
        simulation,
        dotation_status=ProjetStatus.ACCEPTED,
        simu_status=SimulationProjet.STATUS_ACCEPTED,
    )

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        f"{pending.id},{accepted.id}",
    )

    assert response.status_code == 200
    assert response.headers.get("HX-Refresh") != "true"
    assert "Vous allez passer 2 projets au statut" in _content(response)


def test_bulk_status_update_skips_notified_projets(
    client_with_user_logged, collegue, simulation
):
    sp_ok = _make_simu_projet(
        collegue,
        simulation,
        dotation_status=ProjetStatus.ACCEPTED,
        simu_status=SimulationProjet.STATUS_ACCEPTED,
    )
    sp_notified = _make_simu_projet(
        collegue,
        simulation,
        dotation_status=ProjetStatus.ACCEPTED,
        simu_status=SimulationProjet.STATUS_ACCEPTED,
    )
    sp_notified.enveloppe_projet.notified_at = timezone.now()
    sp_notified.enveloppe_projet.save()

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        f"{sp_ok.id},{sp_notified.id}",
    )

    assert "1 projet de la sélection a été notifié" in _content(response)
    with mock.patch(
        "gsl.projet.models.enveloppe_projet.DsService.update_ds_annotations_for_one_dotation"
    ):
        _bulk_confirm(client_with_user_logged)
    sp_ok.refresh_from_db()
    sp_notified.refresh_from_db()
    assert sp_ok.status == SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED
    assert sp_notified.status == SimulationProjet.STATUS_ACCEPTED


def test_bulk_status_update_empty_selection_shows_error(
    client_with_user_logged, simulation
):
    response = _bulk_launch(
        client_with_user_logged, simulation, SimulationProjet.STATUS_PROCESSING, ""
    )

    assert response.status_code == 200
    assert response.templates[0].name == LAUNCH_TEMPLATE
    assert "Aucun projet" in _content(response)


def test_bulk_status_update_requires_htmx(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    response = client_with_user_logged.post(
        _bulk_url(),
        data=_launch_data(
            simulation, SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED, f"{sp.id}"
        ),
    )
    assert response.status_code == 400


# --------------------------------------------------------------------------
# Pre-flight validation (introduced with the upfront-errors modal)
# --------------------------------------------------------------------------


def test_preflight_to_accepted_with_missing_assiette_returns_preflight_modal(
    client_with_user_logged, collegue, simulation
):
    sp_ok = _make_simu_projet(collegue, simulation)
    sp_blocked = _make_simu_projet(collegue, simulation)
    sp_blocked.enveloppe_projet.assiette = None
    sp_blocked.enveloppe_projet.save()

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp_ok.id},{sp_blocked.id}",
    )

    assert response.status_code == 200
    assert "Vous allez passer 1 projet au statut" in _content(response)
    assert "L'assiette subventionnable est manquante." in _content(response)
    sp_ok.refresh_from_db()
    sp_blocked.refresh_from_db()
    assert sp_ok.status == SimulationProjet.STATUS_PROCESSING
    assert sp_blocked.status == SimulationProjet.STATUS_PROCESSING
    with mock.patch(
        "gsl.projet.models.enveloppe_projet.DsService.update_ds_annotations_for_one_dotation"
    ):
        _bulk_confirm(client_with_user_logged)
    assert BulkActionsJob.objects.get().object_ids == [sp_ok.id]


def test_preflight_to_accepted_with_all_rows_blocked_returns_error_modal(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    sp.enveloppe_projet.assiette = None
    sp.enveloppe_projet.save()

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp.id}",
    )

    assert response.status_code == 200
    assert b"Aucun projet modifiable" in response.content
    assert b"Modifier</button>" not in response.content
    sp.refresh_from_db()
    assert sp.status == SimulationProjet.STATUS_PROCESSING


def test_preflight_to_accepted_without_ds_id_returns_error_modal(
    perimetre_departemental, simulation
):
    user = CollegueFactory(perimetre=perimetre_departemental)
    client = ClientWithLoggedUserFactory(user)
    sp = _make_simu_projet(user, simulation)

    response = _bulk_launch(
        client, simulation, SimulationProjet.STATUS_ACCEPTED, f"{sp.id}"
    )

    assert response.status_code == 200
    assert "pas relié à un profil Démarches Numériques" in _content(response)
    sp.refresh_from_db()
    assert sp.status == SimulationProjet.STATUS_PROCESSING


def test_preflight_without_ds_id_and_no_dn_target_returns_error(
    perimetre_departemental, simulation
):
    user = CollegueFactory(perimetre=perimetre_departemental)
    client = ClientWithLoggedUserFactory(user)
    sp = _make_simu_projet(user, simulation)

    response = _bulk_launch(
        client, simulation, SimulationProjet.STATUS_PROVISIONALLY_REFUSED, f"{sp.id}"
    )

    assert response.status_code == 200
    assert "pas relié à un profil Démarches Numériques" in _content(response)
    sp.refresh_from_db()
    assert sp.status == SimulationProjet.STATUS_PROCESSING


def test_preflight_montant_exceeds_assiette_blocks_row(
    client_with_user_logged, collegue, simulation
):
    sp_ok = _make_simu_projet(collegue, simulation)
    sp_blocked = _make_simu_projet(collegue, simulation)
    sp_blocked.enveloppe_projet.assiette = 100
    sp_blocked.enveloppe_projet.save()
    sp_blocked.montant = 5000
    sp_blocked.save()

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp_ok.id},{sp_blocked.id}",
    )

    assert response.status_code == 200
    assert "Vous allez passer 1 projet au statut" in _content(response)
    assert "est inférieure au montant accordé" in _content(response)


def test_preflight_groups_blockers_by_reason(
    client_with_user_logged, collegue, simulation
):
    sp_ok = _make_simu_projet(collegue, simulation)
    sp_missing = _make_simu_projet(collegue, simulation)
    sp_missing.enveloppe_projet.assiette = None
    sp_missing.enveloppe_projet.save()
    sp_exceeds = _make_simu_projet(collegue, simulation)
    sp_exceeds.enveloppe_projet.assiette = 100
    sp_exceeds.enveloppe_projet.save()
    sp_exceeds.montant = 5000
    sp_exceeds.save()

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp_ok.id},{sp_missing.id},{sp_exceeds.id}",
    )

    assert "L'assiette subventionnable est manquante." in _content(response)
    assert "est inférieure au montant accordé" in _content(response)


def test_preflight_with_no_blockers_falls_through_to_confirm_modal(
    client_with_user_logged, collegue, simulation
):
    sp1 = _make_simu_projet(collegue, simulation)
    sp2 = _make_simu_projet(collegue, simulation)

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp1.id},{sp2.id}",
    )

    assert response.status_code == 200
    assert "Vous allez passer 2 projets au statut" in _content(response)
    assert b"Modifier</button>" in response.content
    assert b"ne peut pas" not in response.content
    assert b"ne peuvent pas" not in response.content


def test_preflight_modal_for_dn_target_posts_to_job_start(
    client_with_user_logged, collegue, simulation
):
    sp_ok = _make_simu_projet(collegue, simulation)
    sp_blocked = _make_simu_projet(collegue, simulation)
    sp_blocked.enveloppe_projet.assiette = None
    sp_blocked.enveloppe_projet.save()

    response = _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp_ok.id},{sp_blocked.id}",
    )

    assert _bulk_url().encode() in response.content


def test_preflight_survivors_posted_back_commits_via_async_job(
    client_with_user_logged, collegue, simulation
):
    sp_ok = _make_simu_projet(collegue, simulation)

    _bulk_launch(
        client_with_user_logged,
        simulation,
        SimulationProjet.STATUS_ACCEPTED,
        f"{sp_ok.id}",
    )
    with mock.patch(
        "gsl.projet.models.enveloppe_projet.DsService.update_ds_annotations_for_one_dotation"
    ):
        response = _bulk_confirm(client_with_user_logged)

    # Smoke test that the async path accepts the survivors list produced by
    # the preflight step. Full job coverage lives in test_bulk_status_job_views.
    assert response.status_code in (200, 204)
