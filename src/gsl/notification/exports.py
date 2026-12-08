import io
import logging
import mimetypes
import tempfile
import zipfile
from operator import attrgetter
from pathlib import Path

from django.core.files.storage import default_storage
from django.db import models
from django.utils import timezone
from django.utils.text import slugify
from pikepdf import Pdf

from gsl.core.models import BulkActionsJob
from gsl.notification.models import GeneratedDocument

logger = logging.getLogger(__name__)

EXPORT_PREFIX = "tmp/notifications/exports"
EXPORT_URL_TTL = 900  # 15 minutes

# The document type of a run that generates both documents of each projet.
ARRETE_ET_LETTRE = "arrete_et_lettre"

SELECTED_TYPES_BY_CHOICE: dict[str, frozenset[GeneratedDocument.Type]] = {
    GeneratedDocument.Type.ARRETE: frozenset({GeneratedDocument.Type.ARRETE}),
    GeneratedDocument.Type.LETTRE: frozenset({GeneratedDocument.Type.LETTRE}),
    ARRETE_ET_LETTRE: frozenset(
        {GeneratedDocument.Type.ARRETE, GeneratedDocument.Type.LETTRE}
    ),
    GeneratedDocument.Type.LETTRE_REFUS: frozenset(
        {GeneratedDocument.Type.LETTRE_REFUS}
    ),
}


class ExportFormat(models.TextChoices):
    PER_DOCUMENT = "un_pdf_par_document", "Un PDF par document"
    MERGED = "un_seul_pdf_ensemble", "Un seul PDF pour l'ensemble"
    PER_PROJET = "un_pdf_par_projet", "Un PDF par projet (lettre + arrêté)"
    MERGED_BY_PROJET = (
        "un_seul_pdf_groupe_par_projet",
        "Un seul PDF pour l'ensemble groupé par projet",
    )


def selected_types(document_type: str) -> list[GeneratedDocument.Type]:
    """The document types a run of `document_type` generates, one each per projet."""
    return sorted(SELECTED_TYPES_BY_CHOICE[document_type], key=attrgetter("rank"))


def render_dir(job: BulkActionsJob) -> Path:
    # Every object of a job is processed by the same task run, hence on the
    # same worker.
    return Path(tempfile.gettempdir()) / f"bulk-export-{job.pk}"


def pdf_path(directory: Path, document: GeneratedDocument) -> Path:
    return directory / f"{document.pk}.pdf"


def export_dir(job: BulkActionsJob) -> str:
    return f"{EXPORT_PREFIX}/{job.pk}"


def export_download_url(job: BulkActionsJob) -> str:
    _, filenames = default_storage.listdir(export_dir(job))
    filename = filenames[0]
    key = f"{export_dir(job)}/{filename}"
    try:
        return default_storage.url(
            key,
            parameters={
                "ResponseContentDisposition": f'attachment; filename="{filename}"',
                "ResponseContentType": mimetypes.guess_type(filename)[0],
            },
            expire=EXPORT_URL_TTL,
        )
    except TypeError:
        # Non-S3 backends (e.g. InMemoryStorage in tests) don't accept the
        # presign kwargs; fall back to the plain url.
        return default_storage.url(key)


def assemble_export(job: BulkActionsJob) -> tuple[str, bytes]:
    """The file to download, built in the job's export format from the PDFs
    rendered in its render directory."""
    documents_by_projet = _documents_by_projet(job)
    directory = render_dir(job)
    document_type = job.params["document_type"]
    export_format = job.params["export_format"]
    if export_format == ExportFormat.MERGED:
        return _build_single_merged_pdf(documents_by_projet, document_type, directory)
    if export_format == ExportFormat.PER_PROJET:
        return _build_one_pdf_per_project(documents_by_projet, directory)
    if export_format == ExportFormat.MERGED_BY_PROJET:
        return _build_grouped_merged_pdf(documents_by_projet, directory)
    return _build_one_pdf_per_doc(documents_by_projet, directory)


def _documents_by_projet(job: BulkActionsJob) -> list[list[GeneratedDocument]]:
    """For each projet of the job, in its order, its documents in type order."""
    types = selected_types(job.params["document_type"])
    queryset = GeneratedDocument.objects.filter(
        enveloppe_projet_id__in=job.object_ids, type__in=types
    ).select_related(
        "modele",
        "enveloppe_projet__enveloppe",
        "enveloppe_projet__projet__dossier_ds__ds_demandeur",
    )
    by_key = {(doc.enveloppe_projet_id, doc.type): doc for doc in queryset}
    return [
        [by_key[(enveloppe_projet_id, attr)] for attr in types]
        for enveloppe_projet_id in job.object_ids
    ]


def _build_one_pdf_per_doc(documents_by_projet, directory: Path) -> tuple[str, bytes]:
    documents = _grouped_by_type(documents_by_projet)

    if len(documents) == 1:
        document = documents[0]
        pdf_content = pdf_path(directory, document).read_bytes()
        logger.info(f"#1 {document} généré")
        return document.name, pdf_content

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zip_file:
        for i, document in enumerate(documents, start=1):
            zip_file.write(str(pdf_path(directory, document)), arcname=document.name)
            logger.info(f"#{i} {document} généré")
    date_str = timezone.now().strftime("%d-%m-%Y")
    return f"export turgot {date_str}.zip", zip_buffer.getvalue()


def _build_single_merged_pdf(
    documents_by_projet, document_type, directory: Path
) -> tuple[str, bytes]:
    documents = _grouped_by_projet(documents_by_projet)
    merged = _merge_pdfs(directory, documents)
    date_str = timezone.now().strftime("%d-%m-%Y")
    if document_type == ARRETE_ET_LETTRE:
        doc_type_fr = "lettres et arrêtés"
    else:
        doc_type_fr = GeneratedDocument.Type(document_type).short_name.lower()
    return f"export {doc_type_fr} turgot {date_str}.pdf", merged


def _build_one_pdf_per_project(
    documents_by_projet, directory: Path
) -> tuple[str, bytes]:
    if len(documents_by_projet) == 1:
        documents = documents_by_projet[0]
        merged = _merge_pdfs(directory, documents)
        date_str = timezone.now().strftime("%d-%m-%Y")
        dossier = documents[0].enveloppe_projet.dossier_ds
        ds_number = dossier.ds_number
        raison_sociale = slugify(dossier.ds_demandeur.raison_sociale)
        filename = f"lettre et arrêté - {ds_number} - {raison_sociale} - {date_str}.pdf"
        return filename, merged

    date_str = timezone.now().strftime("%d-%m-%Y")
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as zip_file:
        for documents in documents_by_projet:
            merged = _merge_pdfs(directory, documents)
            dossier = documents[0].enveloppe_projet.dossier_ds
            ds_number = dossier.ds_number
            raison_sociale = slugify(dossier.ds_demandeur.raison_sociale)
            filename = f"lettre et arrêté - {ds_number} - {raison_sociale}.pdf"
            zip_file.writestr(filename, merged)
    return f"export turgot {date_str}.zip", zip_buffer.getvalue()


def _build_grouped_merged_pdf(
    documents_by_projet, directory: Path
) -> tuple[str, bytes]:
    documents = _grouped_by_projet(documents_by_projet)
    merged = _merge_pdfs(directory, documents)
    date_str = timezone.now().strftime("%d-%m-%Y")
    return f"export turgot {date_str}.pdf", merged


def _grouped_by_projet(documents_by_projet) -> list[GeneratedDocument]:
    return [document for documents in documents_by_projet for document in documents]


def _grouped_by_type(documents_by_projet) -> list[GeneratedDocument]:
    return [document for column in zip(*documents_by_projet) for document in column]


def _merge_pdfs(directory: Path, documents) -> bytes:
    pdf = Pdf.new()
    for document in documents:
        src = Pdf.open(str(pdf_path(directory, document)))
        pdf.pages.extend(src.pages)
    output = io.BytesIO()
    pdf.save(output)
    return output.getvalue()
