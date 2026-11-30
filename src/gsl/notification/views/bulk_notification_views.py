from formtools.wizard.views import SessionWizardView

from gsl.core.bulk_actions import (
    LAUNCH_TEMPLATE,
    HtmxModalWizardMixin,
    Step,
    render_progress,
)
from gsl.core.matomo import queue_matomo_event
from gsl.core.matomo_constants import (
    MATOMO_ACTION_ENVOI_DN,
    MATOMO_CATEGORY_NOTIFICATION,
)
from gsl.core.tasks import run_bulk_actions_job
from gsl.notification.forms.bulk_notification import (
    NotifyAcceptedLaunchForm,
    NotifyMessageForm,
    NotifyRefusLaunchForm,
)

TEMPLATES = "gsl_notification/modal/bulk_notification/"
LAUNCH_FORM_KWARGS = ("user", "dotation")


MESSAGE = Step(
    name="message",
    form_class=NotifyMessageForm,
    template=TEMPLATES + "message_step.html",
    title="Message de notification",
    form_kwargs=("user", "action"),
    extra_context=("enveloppe_projets", "skipped_count", "decision_label"),
)


class BaseNotifyWizard(HtmxModalWizardMixin, SessionWizardView):
    """
    Notifies DN of the decision on the checked projets, all with the same
    message, then polls the BulkActionsJob until every projet is done.

    The launch step is the trigger button submission, from the projet list
    page. It is only ever rendered when resolving the checked projets fails.
    """

    PAGE = "programmation"
    MATOMO_LABEL: str

    @property
    def dotation(self) -> str:
        return self.kwargs["dotation"]

    def get_storage_namespace(self):
        # One run per dotation, so DETR and DSIL don't collide.
        return self.dotation

    @property
    def user(self):
        return self.request.user

    @property
    def launch_data(self) -> dict:
        return self.get_cleaned_data_for_step(self.steps.first) or {}

    @property
    def enveloppe_projets(self):
        return self.launch_data.get("ids") or []

    @property
    def skipped_count(self) -> int:
        return self.launch_data.get("skipped_count", 0)

    def get_context_data(self, form, **kwargs):
        context = super().get_context_data(form=form, **kwargs)
        context["dotation"] = self.dotation
        return context

    def done(self, form_list, form_dict, **kwargs):
        launch_form, message_form = form_list
        job = message_form.save(launch_form.cleaned_data["ids"])
        run_bulk_actions_job.delay(str(job.pk))
        queue_matomo_event(
            self.request,
            MATOMO_CATEGORY_NOTIFICATION,
            MATOMO_ACTION_ENVOI_DN,
            f"{self.MATOMO_LABEL}:{job.total}",
        )
        return render_progress(self.request, job)


class NotifyRefusWizard(BaseNotifyWizard):
    STEPS = (
        Step(
            "launch",
            NotifyRefusLaunchForm,
            LAUNCH_TEMPLATE,
            form_kwargs=LAUNCH_FORM_KWARGS,
        ),
        MESSAGE,
    )
    MODAL_TITLE = "Notifier les refus et classements sans suite"
    MATOMO_LABEL = "refus_en_masse"
    MENU_LABEL = "Notifier {count} refus ou classements sans suite"
    MENU_ICON = "fr-icon-mail-line"
    decision_label = "refusé(s) ou classé(s) sans suite"


class NotifyAcceptedWizard(BaseNotifyWizard):
    STEPS = (
        Step(
            "launch",
            NotifyAcceptedLaunchForm,
            LAUNCH_TEMPLATE,
            form_kwargs=LAUNCH_FORM_KWARGS,
        ),
        MESSAGE,
    )
    MODAL_TITLE = "Notifier les acceptations"
    MATOMO_LABEL = "acceptation_en_masse"
    MENU_LABEL = "Notifier {count} projets acceptés"
    MENU_ICON = "fr-icon-mail-line"
    decision_label = "accepté(s)"
