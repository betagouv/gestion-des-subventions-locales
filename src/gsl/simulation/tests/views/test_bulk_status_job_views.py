from unittest import mock

import pytest
from django.db import IntegrityError
from django.urls import reverse

from dn.sync.models import Dotation
from gsl.core.bulk_actions import LAUNCH_TEMPLATE
from gsl.core.models import BulkActionsJob
from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueWithDSProfileFactory,
    PerimetreDepartementalFactory,
)
from gsl.programmation.tests.factories import DetrEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.tests.factories import EnveloppeProjetFactory

from ...models import BULK_STATUS_ACTION, SimulationProjet
from ..factories import (
    BulkStatusJobFactory,
    SimulationFactory,
    SimulationProjetFactory,
    make_detr_simu_projet,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def perimetre():
    return PerimetreDepartementalFactory()


@pytest.fixture
def enveloppe(perimetre):
    return DetrEnveloppeFactory(perimetre=perimetre, annee=2025, montant=1_000_000)


@pytest.fixture
def simulation(enveloppe):
    return SimulationFactory(enveloppe=enveloppe)


@pytest.fixture
def collegue(perimetre):
    return CollegueWithDSProfileFactory(perimetre=perimetre)


@pytest.fixture
def client_with_user_logged(collegue):
    return ClientWithLoggedUserFactory(collegue)


def _make_simu_projet(collegue, simulation, **kwargs):
    return make_detr_simu_projet(collegue.perimetre, simulation, **kwargs)


PREFIX = f"{BULK_STATUS_ACTION}_{Dotation.DETR}"
TASK_DELAY = "gsl.simulation.views.bulk_status_views.run_bulk_actions_job.delay"
ALREADY_RUNNING = "Un traitement est déjà en cours sur cette simulation."


def _bulk_post(client, data):
    return client.post(
        reverse("bulk-action", args=[Dotation.DETR, BULK_STATUS_ACTION]),
        data=data,
        headers={"HX-Request": "true"},
    )


def _start(client, simulation, status, ids):
    """Posts the launch step, then the confirm step, which starts the job."""
    launch_data = {
        f"{PREFIX}-current_step": "launch",
        "launch-simulation": simulation.pk,
        "launch-target_status": status,
        "launch-ids": ids,
    }
    response = _bulk_post(client, launch_data)
    if response.templates[0].name == LAUNCH_TEMPLATE:
        return response
    return _bulk_post(client, {f"{PREFIX}-current_step": "confirm"})


def test_start_view_creates_job_and_enqueues_task(
    client_with_user_logged, collegue, simulation
):
    sp1 = _make_simu_projet(collegue, simulation)
    sp2 = _make_simu_projet(collegue, simulation)

    with mock.patch(TASK_DELAY) as task_delay:
        response = _start(
            client_with_user_logged,
            simulation,
            SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
            f"{sp1.id},{sp2.id}",
        )

    assert response.status_code == 200
    assert BulkActionsJob.objects.count() == 1
    job = BulkActionsJob.objects.get()
    assert job.params["simulation_id"] == simulation.pk
    assert job.created_by == collegue
    assert job.params["target_status"] == SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED
    assert sorted(job.object_ids) == sorted([sp1.id, sp2.id])
    assert job.total == 2
    assert job.processed == 0
    task_delay.assert_called_once_with(str(job.pk))
    assert reverse("bulk-action-progress", args=[job.pk]).encode() in response.content
    assert b"every 1s" in response.content


def test_start_view_rejects_invalid_target_status(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    with mock.patch(TASK_DELAY) as task_delay:
        response = _start(client_with_user_logged, simulation, "invalid", f"{sp.id}")
    assert response.templates[0].name == LAUNCH_TEMPLATE
    assert BulkActionsJob.objects.count() == 0
    task_delay.assert_not_called()


def test_start_view_rejects_foreign_perimeter_ids(
    client_with_user_logged, collegue, simulation
):
    mine = _make_simu_projet(collegue, simulation)
    other_perim = PerimetreDepartementalFactory()
    other_env = DetrEnveloppeFactory(perimetre=other_perim, annee=2025)
    other_simu = SimulationFactory(enveloppe=other_env)
    other_dp = EnveloppeProjetFactory(
        status=ProjetStatus.PROCESSING,
        projet__dossier_ds__perimetre=other_perim,
        dotation=Dotation.DETR,
        assiette=10_000,
    )
    outsider = SimulationProjetFactory(
        enveloppe_projet=other_dp,
        status=SimulationProjet.STATUS_PROCESSING,
        montant=1000,
        simulation=other_simu,
    )

    with mock.patch(TASK_DELAY):
        response = _start(
            client_with_user_logged,
            simulation,
            SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
            f"{mine.id},{outsider.id}",
        )
    assert response.templates[0].name == LAUNCH_TEMPLATE
    assert BulkActionsJob.objects.count() == 0


def test_start_view_refuses_duplicate_job_for_same_simulation(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[sp.id],
        status=BulkActionsJob.Status.RUNNING,
    )

    with mock.patch(TASK_DELAY) as task_delay:
        response = _start(
            client_with_user_logged,
            simulation,
            SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
            f"{sp.id}",
        )

    assert response.status_code == 200
    assert ALREADY_RUNNING.encode() in response.content
    assert BulkActionsJob.objects.count() == 1
    task_delay.assert_not_called()


def test_db_constraint_rejects_two_active_jobs_for_same_simulation(
    collegue, simulation
):
    BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[],
        status=BulkActionsJob.Status.RUNNING,
    )
    with pytest.raises(IntegrityError):
        BulkStatusJobFactory(
            simulation=simulation,
            created_by=collegue,
            target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
            simulation_projet_ids=[],
            status=BulkActionsJob.Status.PENDING,
        )


def test_start_view_handles_race_with_integrity_error(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)

    with (
        mock.patch(TASK_DELAY) as task_delay,
        mock.patch(
            "gsl.simulation.forms.BulkStatusConfirmForm.save",
            side_effect=IntegrityError("uq_bulkactionsjob_active_per_lock_key"),
        ),
    ):
        response = _start(
            client_with_user_logged,
            simulation,
            SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
            f"{sp.id}",
        )

    assert response.status_code == 200
    assert ALREADY_RUNNING.encode() in response.content
    task_delay.assert_not_called()


def test_start_view_allows_new_job_once_previous_is_done(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[sp.id],
        status=BulkActionsJob.Status.DONE,
        processed=1,
    )

    with mock.patch(TASK_DELAY) as task_delay:
        response = _start(
            client_with_user_logged,
            simulation,
            SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
            f"{sp.id}",
        )

    assert response.status_code == 200
    assert BulkActionsJob.objects.count() == 2
    task_delay.assert_called_once()


def test_progress_view_returns_running_fragment_with_counts(
    client_with_user_logged, collegue, simulation
):
    job = BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[10, 20, 30, 40, 50],
        status=BulkActionsJob.Status.RUNNING,
        processed=2,
    )
    response = client_with_user_logged.get(
        reverse("bulk-action-progress", args=[job.pk]),
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert b"2 / 5" in response.content
    assert b"every 1s" in response.content


def test_progress_view_returns_done_fragment_with_errors(
    client_with_user_logged, collegue, simulation
):
    job = BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[10, 20, 30],
        status=BulkActionsJob.Status.DONE,
        processed=3,
        report=[
            {
                "object_id": 123,
                "label": "Projet test",
                "message": "L'assiette est manquante.",
            }
        ],
    )
    response = client_with_user_logged.get(
        reverse("bulk-action-progress", args=[job.pk]),
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    assert "2 projets traités avec succès".encode() in response.content
    assert b"Projet test" in response.content
    assert b"assiette est manquante" in response.content
    assert b"Fermer" in response.content
    assert b"every 1s" not in response.content


def test_progress_view_running_keeps_polling(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    job = BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[sp.id],
        status=BulkActionsJob.Status.RUNNING,
        processed=0,
    )

    response = client_with_user_logged.get(
        reverse("bulk-action-progress", args=[job.pk]),
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert b'hx-trigger="every 1s"' in response.content
    assert "HX-Trigger" not in response


def test_progress_view_done_tells_the_page(
    client_with_user_logged, collegue, simulation
):
    sp = _make_simu_projet(collegue, simulation)
    job = BulkStatusJobFactory(
        simulation=simulation,
        created_by=collegue,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[sp.id],
        status=BulkActionsJob.Status.DONE,
        processed=1,
    )

    response = client_with_user_logged.get(
        reverse("bulk-action-progress", args=[job.pk]),
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert b"Fermer" in response.content
    assert BulkActionsJob.DONE_EVENT in response["HX-Trigger"]


def test_progress_view_rejects_foreign_perimeter_job(
    client_with_user_logged, collegue, simulation
):
    other_perim = PerimetreDepartementalFactory()
    other_env = DetrEnveloppeFactory(perimetre=other_perim, annee=2025)
    other_simu = SimulationFactory(enveloppe=other_env)
    other_user = CollegueWithDSProfileFactory(perimetre=other_perim)
    job = BulkStatusJobFactory(
        simulation=other_simu,
        created_by=other_user,
        target_status=SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        simulation_projet_ids=[],
    )
    response = client_with_user_logged.get(
        reverse("bulk-action-progress", args=[job.pk]),
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 404
