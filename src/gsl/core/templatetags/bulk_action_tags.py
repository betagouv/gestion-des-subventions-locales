from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from gsl.core.bulk_actions import MODAL_ID, wizards_for

register = template.Library()

COUNT_PLACEHOLDER = mark_safe("<span data-bulk-count>0</span>")


@register.filter
def bulk_actions(obj, page):
    """The actions of `page` that apply to the row of `obj`, space separated."""
    return " ".join(
        action
        for action, wizard in wizards_for(page).items()
        if wizard.launch_form.applies_to(obj)
    )


@register.inclusion_tag("gsl_core/_bulk_action_menu.html", takes_context=True)
def bulk_action_menu(context, page, dotation):
    items = [
        {
            "action": action,
            "prefix": wizard.prefix_for(dotation),
            "label": format_html(wizard.MENU_LABEL, count=COUNT_PLACEHOLDER),
            "icon": wizard.MENU_ICON,
        }
        for action, wizard in wizards_for(page).items()
    ]
    return {
        "csrf_token": context.get("csrf_token"),
        "dotation": dotation,
        "items": items,
        "modal_id": MODAL_ID,
    }
