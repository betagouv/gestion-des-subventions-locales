import shutil

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from dn.sync.exceptions import DsServiceException
from gsl.core.bulk_actions import JobHandler, register
from gsl.core.models import BulkActionsJob, BulkItemError
from gsl.notification.exports import (
    assemble_export,
    export_dir,
    pdf_path,
    render_dir,
    selected_types,
)
from gsl.notification.utils import (
    count_pdf_pages,
    generate_pdf_pass1,
    generate_pdf_pass2,
)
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
from gsl.projet.models import EnveloppeProjet, Projet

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


def enveloppe_projets_to_export(job: BulkActionsJob):
    return EnveloppeProjet.objects.filter(pk__in=job.object_ids).order_by("pk")


def render_documents(job: BulkActionsJob, enveloppe_projet: EnveloppeProjet) -> None:
    """Renders the PDFs of one projet into the job's render directory."""
    directory = render_dir(job)
    directory.mkdir(exist_ok=True)
    documents = enveloppe_projet.generated_documents.filter(
        type__in=selected_types(job.params["document_type"])
    ).select_related(
        "modele",
        "enveloppe_projet__enveloppe",
        "enveloppe_projet__projet__dossier_ds__ds_demandeur",
    )
    for document in documents:
        pdf = generate_pdf_pass1(document)
        if job.params["with_qr_code"]:
            # The QR codes carry the page number, known once rendered without them.
            pdf = generate_pdf_pass2(document, count_pdf_pages(pdf))
        pdf_path(directory, document).write_bytes(pdf)


def assemble_and_upload(job: BulkActionsJob) -> None:
    """Assembles the rendered PDFs in the export format and stores the file."""
    filename, body = assemble_export(job)
    default_storage.save(f"{export_dir(job)}/{filename}", ContentFile(body))
    shutil.rmtree(render_dir(job))


EXPORT = JobHandler(
    objects=enveloppe_projets_to_export,
    process=render_documents,
    finalize=assemble_and_upload,
)
NOTIFY = JobHandler(objects=projets_to_notify, process=notify)

# Registration order is the menu order.
register(GenerateAcceptedDocumentsWizard, EXPORT)
register(GenerateLettreRefusWizard, EXPORT)
register(NotifyRefusWizard, NOTIFY)
register(NotifyAcceptedWizard, NOTIFY)
