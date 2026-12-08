from django.core.exceptions import ValidationError
from django_fsm import TransitionNotAllowed

from dn.sync.exceptions import DsServiceException
from gsl.core.bulk_actions import JobHandler, register, register_job
from gsl.core.models import BulkActionsJob, BulkItemError

from .forms import SimulationProjetStatusForm
from .models import BULK_STATUS_ACTION, SimulationProjet
from .views.bulk_status_views import BulkStatusWizard


def simulation_projets_to_update(job: BulkActionsJob):
    return (
        SimulationProjet.objects.filter(
            simulation_id=job.params["simulation_id"],
            id__in=job.object_ids,
        )
        .select_related(
            "enveloppe_projet",
            "enveloppe_projet__projet",
            "enveloppe_projet__projet__dossier_ds",
            "simulation",
            "simulation__enveloppe",
        )
        .order_by("id")
    )


def update_status(job: BulkActionsJob, simulation_projet: SimulationProjet) -> None:
    if simulation_projet.enveloppe_projet.is_notified:
        raise BulkItemError("Le projet a été notifié depuis la sélection.")

    form = SimulationProjetStatusForm(
        data={}, instance=simulation_projet, status=job.params["target_status"]
    )
    if not form.is_valid():
        raise BulkItemError(form.error_message)

    try:
        form.save(user=job.created_by)
    except DsServiceException as exc:
        raise BulkItemError(str(exc) or type(exc).__name__) from exc
    except TransitionNotAllowed as exc:
        raise BulkItemError(
            "Le statut du projet a changé depuis la sélection, "
            "le changement de statut n'est plus possible."
        ) from exc
    except ValidationError as exc:
        raise BulkItemError("; ".join(exc.messages)) from exc


register(BulkStatusWizard)
register_job(
    JobHandler(objects=simulation_projets_to_update, process=update_status),
    BULK_STATUS_ACTION,
)
