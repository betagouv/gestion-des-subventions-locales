from dataclasses import replace
from functools import cached_property

from formtools.wizard.views import SessionWizardView

from gsl.core.bulk_actions import (
    LAUNCH_TEMPLATE,
    HtmxModalWizardMixin,
    Step,
    render_progress,
)
from gsl.core.models import BulkActionsJob
from gsl.core.tasks import run_bulk_actions_job
from gsl.notification.exports import (
    ExportFormat,
    export_download_url,
    selected_types,
)
from gsl.notification.forms.bulk_generation import (
    GenerateAcceptedDocumentsLaunchForm,
    GenerateDocumentsCreateForm,
    GenerateDocumentsFormatForm,
    GenerateDocumentsModeleSelectionForm,
    GenerateDocumentsTypeSelectionForm,
    GenerateRefusLettersLaunchForm,
)
from gsl.notification.models import GeneratedDocument

TEMPLATES = "gsl_notification/modal/bulk_generation/"
# The launch step is the trigger button submission, from the projet list page:
# its form resolves the projets the run applies to, hence one per wizard. It is
# only ever rendered when that resolution fails.
ACCEPTED_LAUNCH = Step(
    name="launch",
    form_class=GenerateAcceptedDocumentsLaunchForm,
    template=LAUNCH_TEMPLATE,
)
REFUS_LAUNCH = Step(
    name="launch",
    form_class=GenerateRefusLettersLaunchForm,
    template=LAUNCH_TEMPLATE,
)
TYPE_SELECTION = Step(
    name="type_selection",
    form_class=GenerateDocumentsTypeSelectionForm,
    template=TEMPLATES + "form_step.html",
    title="Types de document",
)
MODELE_SELECTION = Step(
    name="modele_selection",
    form_class=GenerateDocumentsModeleSelectionForm,
    template=TEMPLATES + "modele_selection.html",
    title="Choix des modèles",
    form_kwargs=("document_type", "enveloppe_projets"),
)
FORMAT = Step(
    name="format",
    form_class=GenerateDocumentsFormatForm,
    template=TEMPLATES + "form_step.html",
    title="Format d'export",
    form_kwargs=("document_type",),
)
CREATE = Step(
    name="create",
    form_class=GenerateDocumentsCreateForm,
    template=TEMPLATES + "loading.html",
    title="Téléchargement",
    form_kwargs=("enveloppe_projets",),
    extra_context=("doc_count",),
)


class BaseGenerateDocumentsWizard(HtmxModalWizardMixin, SessionWizardView):
    """
    Generates documents for several projets of a single dotation at once: pick
    the modeles, pick an export format, then hand a BulkActionsJob over to
    celery, which renders the PDFs and assembles the file to download.

    Subclasses declare their flow through STEPS, plus:
    - MODAL_TITLE: the modal title,
    - document_type: the kind of documents the run generates.
    """

    PAGE = "programmation"
    DONE_TEMPLATE = TEMPLATES + "success.html"

    def get_storage_namespace(self):
        # One run per dotation, so DETR and DSIL don't collide.
        return self.kwargs["dotation"]

    @property
    def document_type(self) -> str:
        """The type of document this run generates. Subclasses implement."""
        raise NotImplementedError

    @property
    def selected_types(self) -> list[GeneratedDocument.Type]:
        return selected_types(self.document_type)

    @cached_property
    def enveloppe_projets(self):
        # Resolving the launch step runs an eligibility query over the whole
        # programmation, and every later step is built from its result.
        launch_data = self.get_cleaned_data_for_step(self.steps.first) or {}
        return launch_data.get("ids") or []

    @property
    def doc_count(self) -> int:
        return len(self.enveloppe_projets) * len(self.selected_types)

    def get_form_kwargs(self, step=None):
        kwargs = super().get_form_kwargs(step)
        kwargs.update(
            {
                "user": self.request.user,
                "dotation": self.kwargs["dotation"],
            }
        )
        return kwargs

    def get_context_data(self, form, **kwargs):
        context = super().get_context_data(form=form, **kwargs)
        context["dotation"] = self.kwargs["dotation"]
        return context

    def done(self, form_list, form_dict, **kwargs):
        merged_data = self.get_merged_cleaned_data(form_dict)

        enveloppe_projets = form_dict[CREATE.name].save(
            modeles=form_dict[MODELE_SELECTION.name].selected_modeles,
            overwrite_strategy=merged_data.get("overwrite_strategy"),
        )

        job = BulkActionsJob.objects.create(
            action=self.action,
            created_by=self.request.user,
            object_ids=[enveloppe_projet.pk for enveloppe_projet in enveloppe_projets],
            params={
                "export_format": merged_data.get("export_format"),
                "document_type": self.document_type,
                "with_qr_code": merged_data.get("with_qr_code"),
            },
        )
        run_bulk_actions_job.delay(str(job.pk))
        return render_progress(self.request, job)

    @classmethod
    def get_job_context(cls, job) -> dict:
        # The file to download only exists once the job succeeded.
        if job.is_unfinished or job.has_errors:
            return {}
        return {
            "download_url": export_download_url(job),
            "doc_count": len(job.object_ids)
            * len(selected_types(job.params["document_type"])),
            "export_format": job.params["export_format"],
            "ExportFormat": ExportFormat,
        }


class GenerateAcceptedDocumentsWizard(BaseGenerateDocumentsWizard):
    """Arrêtés and lettres de notification of accepted projets."""

    STEPS = (
        ACCEPTED_LAUNCH,
        TYPE_SELECTION,
        MODELE_SELECTION,
        FORMAT,
        CREATE,
    )

    MODAL_TITLE = "Générer les documents"
    MENU_LABEL = "Générer {count} arrêtés et lettres d'acceptation"
    MENU_ICON = "fr-icon-mail-add-line"

    @cached_property
    def document_type(self):
        type_selection_data = self.get_cleaned_data_for_step(TYPE_SELECTION.name) or {}
        return type_selection_data.get("document_type")


class GenerateLettreRefusWizard(BaseGenerateDocumentsWizard):
    """
    Lettres de refus of refused or dismissed projets. No type selection step:
    there is only one type of document to generate.
    """

    STEPS = (
        REFUS_LAUNCH,
        replace(MODELE_SELECTION, title="Choix du modèle"),
        FORMAT,
        CREATE,
    )

    MODAL_TITLE = "Générer les lettres de refus ou de classement sans suite"
    MENU_LABEL = "Générer {count} lettres de refus ou de classement sans suite"
    MENU_ICON = "fr-icon-mail-add-line"

    document_type = GeneratedDocument.Type.LETTRE_REFUS
