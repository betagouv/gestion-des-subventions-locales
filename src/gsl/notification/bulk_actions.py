from dn.sync.exceptions import DsServiceException
from gsl.core.bulk_actions import JobHandler, register, register_job
from gsl.core.models import BulkActionsJob, BulkItemError
from gsl.notification.views.bulk_notification_views import (
    NotifyAcceptedWizard,
    NotifyRefusWizard,
)
from gsl.notification.views.generate_document_for_multiple_projets_views import (
    GenerateAcceptedDocumentsWizard,
    GenerateLettreRefusWizard,
)
from gsl.programmation.constants import BulkAction
from gsl.projet.constants import ProjetStatus
from gsl.projet.models import Projet

NOTIFIED_STATUSES = {
    BulkAction.NOTIFY_REFUS: (ProjetStatus.NEGATIVE, "refusé ou classé sans suite"),
    BulkAction.NOTIFY_ACCEPTED: ((ProjetStatus.ACCEPTED,), "accepté"),
}


def projets_to_notify(job: BulkActionsJob):
    return (
        Projet.objects.filter(pk__in=job.object_ids)
        .select_related("dossier_ds")
        .order_by("pk")
    )


def notify(job: BulkActionsJob, projet: Projet) -> None:
    statuses, status_label = NOTIFIED_STATUSES[job.action]
    campagne = projet.most_recent_campagne
    if projet.all_dotations_are_notified:
        raise BulkItemError("Le projet a été notifié depuis la sélection.")
    if projet.status_for(campagne) not in statuses:
        raise BulkItemError(f"Le projet n'est plus {status_label}.")
    if (
        projet.enveloppeprojet_set.for_campagne(campagne)
        .without_signed_document()
        .exists()
    ):
        raise BulkItemError("Il manque des documents signés obligatoires.")
    if not projet.dossier_ds.is_instructeur(job.created_by):
        raise BulkItemError("Vous n'êtes pas instructeur de ce dossier.")
    try:
        projet.notify(job.created_by, motivation=job.params["motivation"])
    except DsServiceException as exc:
        raise BulkItemError(str(exc) or type(exc).__name__) from exc


register(
    GenerateAcceptedDocumentsWizard,
    GenerateLettreRefusWizard,
    NotifyRefusWizard,
    NotifyAcceptedWizard,
)
register_job(
    JobHandler(objects=projets_to_notify, process=notify),
    *NOTIFIED_STATUSES,
)
