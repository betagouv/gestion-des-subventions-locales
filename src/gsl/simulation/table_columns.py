from urllib.parse import urlencode

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import format_html

from gsl.core import table_columns as core_columns
from gsl.core.table_columns import (
    CellLink,
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
)
from gsl.core.templatetags.gsl_filters import euro_value, percent_value
from gsl.projet.table_columns import _wrap_emoji
from ui.templatetags.ui_tags import ui_status_badge


class Intitule(core_columns.Intitule):
    link = CellLink(fr_link=True, title_from_value=True)

    def link_url(self, context):
        base = reverse("projet:get-projet", kwargs={"projet_id": context["projet"].id})
        request = context.get("request")
        if request:
            return f"{base}?{urlencode({'back': request.get_full_path()})}"
        return base


class Dotation(Column):
    key = "dotation"
    label = "Dotation"

    def value(self, context):
        return " et ".join(context["projet"].dotations)


class CoutTotal(MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet (€)"
    path = "projet.dossier_ds.finance_cout_total"
    decimals = 2
    aggregate_key = "total_cost"
    sort_param = "cout"


class MontantSollicite(MoneyColumn):
    key = "montant_sollicite"
    label = "Montant sollicité (€)"
    path = "projet.dossier_ds.demande_montant"
    decimals = 2
    aggregate_key = "total_amount_asked"
    sort_param = "montant_sollicite"


class TauxSollicite(PercentColumn):
    key = "taux_sollicite"
    label = "Taux sollicité (%)"
    path = "enveloppe_projet.taux_de_subvention_sollicite"


class Assiette(MoneyColumn):
    key = "assiette"
    label = "Assiette (€)"
    path = "simu.enveloppe_projet.assiette"
    decimals = 2
    template_name = "gsl_simulation/table_cells/assiette.html"
    sort_param = "assiette"

    def other_dotation_value(self, context):
        return euro_value(context["other_dotation"].assiette, 2)


class MontantRetenu(MoneyColumn):
    key = "montant_retenu"
    label = "Montant prévisionnel accordé (€)"
    path = "simu.montant"
    decimals = 2
    template_name = "gsl_simulation/table_cells/montant_retenu.html"
    aggregate_key = "total_amount_granted"
    aggregate_id = "total-amount-granted"
    sort_param = "montant_previsionnel"

    def other_dotation_value(self, context):
        simu = context["other_dotation"].last_updated_simulation_projet
        if not simu:
            return "—"
        return format_html("<b>{}</b>", euro_value(simu.montant, 2))


class Taux(PercentColumn):
    key = "taux"
    label = "Taux (%)"
    path = "simu.taux"
    template_name = "gsl_simulation/table_cells/taux.html"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette si elle est renseignée, sinon il est calculé en fonction du coût total du projet."
    sort_param = "taux"

    def other_dotation_value(self, context):
        simu = context["other_dotation"].last_updated_simulation_projet
        if not simu:
            return "—"
        return format_html("<b>{}</b>", percent_value(simu.taux, 2))


class Statut(Column):
    key = "statut"
    label = "Statut"
    path = "simu.get_status_display"
    template_name = "gsl_simulation/table_cells/statut.html"
    sticky = StickyPosition.RIGHT_1
    td_class = "gsl-projet-table__cell--status"
    width = ColumnWidth.MIN_180

    def other_dotation_value(self, context):
        simu = context["other_dotation"].last_updated_simulation_projet
        if not simu:
            return ""
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            _wrap_emoji(simu.get_status_display()),
        )


class Notification(core_columns.Notification):
    sort_param = "notification"

    def other_dotation_value(self, context):
        status = context["other_dotation"].notification_status
        if not status:
            return "/"
        return render_to_string(
            "ui/components/status_badge.html",
            ui_status_badge(type=status, **{"class": "fr-badge--sm"}),
        )


class Comment1(core_columns.Comment1):
    template_name = "gsl_simulation/table_cells/comment.html"


class Comment2(core_columns.Comment2):
    template_name = "gsl_simulation/table_cells/comment.html"


class Comment3(core_columns.Comment3):
    template_name = "gsl_simulation/table_cells/comment.html"


SIMULATION_TABLE_COLUMNS = (
    core_columns.DateDepot(),
    Intitule(),
    core_columns.NumeroDn(),
    core_columns.Demandeur(),
    core_columns.Arrondissement(),
    core_columns.Epci(),
    core_columns.NomDemandeur(),
    core_columns.DotationsSollicitees(),
    core_columns.DateDebutProjet(),
    core_columns.DateFinProjet(),
    core_columns.BudgetVertDemandeur(),
    core_columns.BudgetVertInstructeur(),
    core_columns.Cofinancements(),
    core_columns.Zonage(),
    core_columns.Contractualisation(),
    Dotation(),
    CoutTotal(),
    MontantSollicite(),
    TauxSollicite(),
    Assiette(),
    MontantRetenu(),
    Taux(),
    core_columns.Categorie(),
    core_columns.CompletedDossier(),
    core_columns.Priority(),
    Comment1(),
    Comment2(),
    Comment3(),
    core_columns.AnnotationsChampLibre1(),
    core_columns.AnnotationsChampLibre2(),
    core_columns.AnnotationsChampLibre3(),
    core_columns.SeuilCommissionDetr(),
    core_columns.AvisCommissionDetr(),
    Statut(),
    Notification(),
)


def columns_for_dotation(dotation):
    return tuple(
        column for column in SIMULATION_TABLE_COLUMNS if dotation in column.dotations
    )
