from collections.abc import Callable
from dataclasses import dataclass

from django.shortcuts import get_object_or_404, render
from django.utils.functional import classproperty
from django_htmx.http import trigger_client_event

from dn.sync.models import Dotation
from gsl.core.decorators import htmx_only
from gsl.core.exceptions import Http404
from gsl.core.models import BulkActionsJob
from gsl.programmation.constants import BulkAction

# The id of the dialog in gsl_core/_bulk_action_modal.html.
MODAL_ID = "bulk-action-modal"
LAUNCH_TEMPLATE = "gsl_core/modal_wizard/launch.html"
PROGRESS_TEMPLATE = "gsl_core/modal_wizard/progress.html"
DONE_TEMPLATE = "gsl_core/modal_wizard/done.html"


@dataclass(frozen=True)
class Step:
    """
    `form_kwargs` and `extra_context` name wizard attributes: each entry `foo`
    is read from the wizard as `self.foo`, and passed either to the step's form
    or to its template context. A wizard is free to make one a cached_property
    when it is expensive to resolve.
    """

    name: str
    form_class: type
    template: str
    title: str = ""
    form_kwargs: tuple[str, ...] = ()
    extra_context: tuple[str, ...] = ()


class HtmxModalWizardMixin:
    """
    Plumbing for a formtools wizard rendered inside a DSFR modal and driven by
    htmx: the page holds the modal, opens it and posts the first step; each
    response swaps the modal content in place.

    Mix into a WizardView. A wizard is entirely described by its `STEPS` and
    its modal identifiers; nothing here knows what it generates. Its first
    step's form names the BulkAction it runs.
    """

    STEPS: tuple[Step, ...] = ()

    # The page whose menu and table rows offer the action.
    PAGE: str = ""
    MODAL_TITLE: str = ""
    # `{count}` marks where the menu shows the number of selected rows.
    MENU_LABEL: str = ""
    MENU_ICON: str = ""
    # Rendered once the job is done.
    DONE_TEMPLATE: str = DONE_TEMPLATE
    modal_id = MODAL_ID

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # formtools builds the flow from form_list, read once at as_view() time.
        cls.form_list = [(step.name, step.form_class) for step in cls.STEPS]

    @classproperty
    def launch_form(cls) -> type:
        return cls.STEPS[0].form_class

    @classproperty
    def action(cls) -> BulkAction:
        return cls.launch_form.action

    @classproperty
    def total_steps(cls) -> int:
        """Every step but the first, which is submitted from outside the
        modal and never appears in the stepper."""
        return len(cls.STEPS) - 1

    def get_step(self, name: str) -> Step:
        return next(step for step in self.STEPS if step.name == name)

    @property
    def current_step(self) -> Step:
        return self.get_step(self.steps.current)

    def get_hook_values(self, hook_names: tuple[str, ...]) -> dict:
        return {name: getattr(self, name) for name in hook_names}

    @classmethod
    def get_job_context(cls, job) -> dict:
        """Extra context of the templates rendered from the job alone, once the
        wizard is done: its progress, then its done template."""
        return {}

    @classmethod
    def prefix_for(cls, namespace: str) -> str:
        return f"{cls.action}_{namespace}" if namespace else cls.action

    def get_prefix(self, request, *args, **kwargs):
        return self.prefix_for(self.get_storage_namespace())

    def get_storage_namespace(self) -> str:
        """
        Isolates concurrent runs of the same wizard from each other in the
        session storage. Subclasses override.
        """
        return ""

    def get_form_kwargs(self, step=None):
        kwargs = super().get_form_kwargs(step)
        kwargs.update(self.get_hook_values(self.get_step(step).form_kwargs))
        return kwargs

    def get_template_names(self):
        return [self.current_step.template]

    def get_context_data(self, form, **kwargs):
        context = super().get_context_data(form=form, **kwargs)
        context.update(
            {
                "modal_id": self.modal_id,
                "modal_title": self.MODAL_TITLE,
                "bulk_action": self.action,
                "total_steps": self.total_steps,
            }
        )
        context.update(self.get_stepper_context())
        context.update(self.get_hook_values(self.current_step.extra_context))
        return context

    def get_stepper_context(self) -> dict:
        stepper_steps = self.STEPS[1:]
        if self.current_step not in stepper_steps:
            return {}
        position = stepper_steps.index(self.current_step)
        next_steps = stepper_steps[position + 1 :]
        return {
            "current_step_id": position + 1,
            "current_step_title": self.current_step.title,
            "next_step_title": next_steps[0].title if next_steps else "",
        }

    def post(self, request, *args, **kwargs):
        if request.POST.get(f"{self.prefix}-current_step") == self.steps.first:
            # A new run starts: drop whatever a previous, abandoned one left in
            # the session. formtools only resets its storage once a run reaches
            # done(), and a modal can be closed at any step.
            self.storage.reset()
        return super().post(request, *args, **kwargs)

    def get_merged_cleaned_data(self, form_dict) -> dict:
        """Every step's cleaned_data, merged in flow order: later steps win."""
        merged_data = {}
        for step_form in form_dict.values():
            merged_data.update(step_form.cleaned_data)
        return merged_data


@dataclass(frozen=True)
class JobHandler:
    """
    How a BulkActionsJob processes its objects, one at a time:
    - objects(job): the queryset to process, in order,
    - process(job, obj): raises BulkItemError when obj fails,
    - finalize(job): optional, run once every object is processed.
    """

    objects: Callable
    process: Callable
    finalize: Callable | None = None


# Filled by each app's bulk_actions module, autodiscovered at startup.
WIZARDS = {}
WIZARD_VIEWS = {}
JOB_HANDLERS = {}


def register(wizard, job_handler: JobHandler | None = None):
    WIZARDS[wizard.action] = wizard
    WIZARD_VIEWS[wizard.action] = wizard.as_view()
    if job_handler is not None:
        JOB_HANDLERS[wizard.action] = job_handler


def wizards_for(page: str) -> dict:
    return {action: wizard for action, wizard in WIZARDS.items() if wizard.PAGE == page}


@htmx_only
def bulk_action_wizard(request, dotation, action):
    if dotation not in Dotation.values:
        raise Http404(user_message="Dotation inconnue")
    if action not in WIZARD_VIEWS:
        raise Http404(user_message="Action inconnue")
    return WIZARD_VIEWS[action](request, dotation=dotation)


def render_progress(request, job: BulkActionsJob):
    """The job's progress while it runs, polled again until the job is done,
    then the wizard's done template."""
    wizard = WIZARDS[job.action]
    context = {
        "job": job,
        "modal_id": MODAL_ID,
        "modal_title": wizard.MODAL_TITLE,
        **wizard.get_job_context(job),
    }
    if job.is_unfinished:
        return render(request, PROGRESS_TEMPLATE, context)
    response = render(request, wizard.DONE_TEMPLATE, context)
    return trigger_client_event(response, BulkActionsJob.DONE_EVENT)


@htmx_only
def bulk_action_progress(request, pk):
    job = get_object_or_404(BulkActionsJob, pk=pk, created_by=request.user)
    return render_progress(request, job)
