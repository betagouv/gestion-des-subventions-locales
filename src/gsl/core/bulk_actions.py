from collections.abc import Callable
from dataclasses import dataclass

from dn.sync.models import Dotation
from gsl.core.decorators import htmx_only
from gsl.core.exceptions import Http404

# The id of the dialog in gsl_core/_bulk_action_modal.html.
MODAL_ID = "bulk-action-modal"


@dataclass(frozen=True)
class JobHandler:
    """
    How a BulkActionsJob processes its objects, one at a time:
    - objects(job): the queryset to process, in order,
    - process(job, obj): raises BulkItemError when obj fails.
    """

    objects: Callable
    process: Callable


# Filled by each app's bulk_actions module, autodiscovered at startup.
WIZARDS = {}
WIZARD_VIEWS = {}
JOB_HANDLERS = {}


def register(*wizards):
    for wizard in wizards:
        WIZARDS[wizard.action] = wizard
        WIZARD_VIEWS[wizard.action] = wizard.as_view()


def register_job(handler: JobHandler, *actions):
    for action in actions:
        JOB_HANDLERS[action] = handler


@htmx_only
def bulk_action_wizard(request, dotation, action):
    if dotation not in Dotation.values:
        raise Http404(user_message="Dotation inconnue")
    if action not in WIZARD_VIEWS:
        raise Http404(user_message="Action inconnue")
    return WIZARD_VIEWS[action](request, dotation=dotation)
