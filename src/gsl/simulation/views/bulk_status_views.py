from django.core.exceptions import ValidationError
from django.db import IntegrityError
from formtools.wizard.views import SessionWizardView

from gsl.core.bulk_actions import (
    LAUNCH_TEMPLATE,
    HtmxModalWizardMixin,
    Step,
    render_progress,
)
from gsl.core.matomo import queue_matomo_event
from gsl.core.matomo_constants import (
    MATOMO_ACTION_CHANGEMENT_STATUT_BULK,
    MATOMO_CATEGORY_SIMULATION,
)
from gsl.core.tasks import run_bulk_actions_job

from ..forms import ALREADY_RUNNING, BulkStatusConfirmForm, BulkStatusLaunchForm


class BulkStatusWizard(HtmxModalWizardMixin, SessionWizardView):
    """
    Moves the checked rows of a simulation to the same status, then polls the
    BulkActionsJob until every row is done.

    The launch step is the menu submission, from the simulation page. It is
    only ever rendered when resolving the checked rows fails.
    """

    STEPS = (
        Step(
            "launch",
            BulkStatusLaunchForm,
            LAUNCH_TEMPLATE,
            form_kwargs=("user", "dotation"),
        ),
        Step(
            "confirm",
            BulkStatusConfirmForm,
            "htmx/bulk_status_confirm_step.html",
            title="Confirmation",
            form_kwargs=("user",),
            extra_context=(
                "simulation_projets",
                "target_status",
                "skipped_count",
                "blockers_summary",
            ),
        ),
    )
    PAGE = "simulation"
    MODAL_TITLE = "Modifier le statut des projets"

    @property
    def dotation(self) -> str:
        return self.kwargs["dotation"]

    def get_storage_namespace(self):
        return self.dotation

    @property
    def user(self):
        return self.request.user

    @property
    def launch_data(self) -> dict:
        return self.get_cleaned_data_for_step(self.steps.first) or {}

    @property
    def simulation_projets(self):
        return self.launch_data.get("ids") or []

    @property
    def target_status(self) -> str:
        return self.launch_data.get("target_status", "")

    @property
    def skipped_count(self) -> int:
        return self.launch_data.get("skipped_count", 0)

    @property
    def blockers_summary(self) -> dict[str, list[str]]:
        """Blocked row labels grouped by message, like a job report."""
        summary: dict[str, list[str]] = {}
        for label, message in self.launch_data.get("blockers", []):
            summary.setdefault(message, []).append(label)
        return summary

    def get_context_data(self, form, **kwargs):
        context = super().get_context_data(form=form, **kwargs)
        context["dotation"] = self.dotation
        return context

    def done(self, form_list, form_dict, **kwargs):
        launch_form, confirm_form = form_list
        launch_data = launch_form.cleaned_data
        try:
            job = confirm_form.save(
                launch_data["simulation"],
                launch_data["target_status"],
                launch_data["ids"],
            )
        except IntegrityError:
            # Another run on the same simulation was saved since the launch step:
            # the lock constraint of BulkActionsJob rejects this one.
            launch_form.add_error(None, ValidationError(ALREADY_RUNNING))
            self.storage.current_step = self.steps.first
            return self.render(launch_form)
        run_bulk_actions_job.delay(str(job.pk))
        queue_matomo_event(
            self.request,
            MATOMO_CATEGORY_SIMULATION,
            MATOMO_ACTION_CHANGEMENT_STATUT_BULK,
            f"{job.params['target_status']}:{job.total}",
        )
        return render_progress(self.request, job)
