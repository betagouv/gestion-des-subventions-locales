from django.template.loader import render_to_string
from django.utils.html import format_html

from dn.sync.models import Dotation as DotationChoices
from gsl.core.columns import (
    ChoiceColumn,
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
    TextAlign,
    YesNoColumn,
)
from gsl.core.templatetags.gsl_filters import euro_value, percent_value
from gsl.projet.constants import NotificationStatus, ProjetStatus
from ui.templatetags.ui_tags import ui_status_badge


def wrap_emoji(display_str):
    emoji, text = display_str.split(" ", 1)
    return format_html('<span aria-hidden="true">{}</span> {}', emoji, text)


class Dotation(Column):
    key = "dotation"
    label = "Dotation"
    path = "enveloppe_projet.dotation"


class TauxSollicite(PercentColumn):
    key = "taux_sollicite"
    label = "Taux sollicité (%)"
    path = "enveloppe_projet.taux_de_subvention_sollicite"


class Assiette(MoneyColumn):
    key = "assiette"
    label = "Assiette\u202f(€)"
    path = "enveloppe_projet.assiette"
    decimals = 2
    sort_param = "assiette"

    def other_dotation_value(self, other_dotation):
        return euro_value(other_dotation.assiette, 2)


class MontantRetenu(MoneyColumn):
    key = "montant_retenu"
    label = "Montant retenu\u202f(€)"
    path = "enveloppe_projet.montant_retenu"
    decimals = 2
    aggregate_key = "total_amount_granted"
    sort_param = "montant_retenu"

    def to_html(self, value):
        if value is None:
            return super().to_html(value)
        return format_html(
            '<div class="gsl-projet-table__montant-retenu">{}</div>',
            super().to_html(value),
        )

    def other_dotation_value(self, other_dotation):
        return euro_value(other_dotation.montant_retenu, 2)


class Taux(PercentColumn):
    key = "taux"
    label = "Taux de subvention (%)"
    path = "enveloppe_projet.taux_retenu"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette (ou du coût total du projet si l'assiette n'est pas renseignée) et du montant retenu."
    width = ColumnWidth.MIN_105
    sort_param = "taux"

    def other_dotation_value(self, other_dotation):
        return percent_value(other_dotation.taux_retenu, 2)


class Categorie(Column):
    key = "categorie"
    label = "Catégorie d'opération"
    path = "enveloppe_projet.categorie_label"
    max_3_lines = True
    width = ColumnWidth.MIN_180

    def other_dotation_value(self, other_dotation):
        return other_dotation.categorie_label


class Statut(ChoiceColumn):
    key = "statut"
    label = "Statut"
    path = "enveloppe_projet.status"
    td_class = "gsl-nowrap"
    sticky = StickyPosition.RIGHT_1
    width = ColumnWidth.MIN_140
    text_align = TextAlign.CENTER

    def value(self, enveloppe_projet):
        return ProjetStatus(super().value(enveloppe_projet))

    def to_html(self, value):
        if not value:
            return ""
        return format_html(
            '<span class="projet_status__{}">{}</span>',
            value.value,
            wrap_emoji(value.label),
        )

    def other_dotation_value(self, other_dotation):
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            wrap_emoji(other_dotation.get_status_display()),
        )


class Notification(ChoiceColumn):
    key = "notification"
    label = "Notification"
    path = "enveloppe_projet.notification_status"
    template_name = "gsl_core/table_cells/notification.html"
    sticky = StickyPosition.RIGHT_2
    text_align = TextAlign.CENTER

    def value(self, enveloppe_projet):
        status = super().value(enveloppe_projet)
        return NotificationStatus(status) if status else None

    def other_dotation_value(self, other_dotation):
        status = other_dotation.notification_status
        if not status:
            return "/"
        return render_to_string(
            "ui/components/status_badge.html",
            ui_status_badge(type=status, **{"class": "fr-badge--sm"}),
        )


class AvisCommissionDetr(YesNoColumn):
    key = "avis_commission_detr"
    label = "Avis de la commission"
    path = "enveloppe_projet.detr_avis_commission"
    dotations = frozenset({DotationChoices.DETR})
    displayed_by_default = False
