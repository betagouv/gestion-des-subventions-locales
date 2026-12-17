from django.template.loader import render_to_string
from django.utils.html import format_html

from gsl.core.columns import (
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
)
from gsl.core.tables import Table
from gsl.core.templatetags.gsl_filters import euro_value, percent_value
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.projet.tables import _wrap_emoji
from ui.templatetags.ui_tags import ui_status_badge


class SimulationColumn(Column):
    root = "simu"


class Dotation(projet_columns.ProjetColumn):
    key = "dotation"
    label = "Dotation"

    def value(self, projet):
        return " et ".join(projet.dotations)


class CoutTotal(projet_columns.ProjetColumn, MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet (€)"
    path = "dossier_ds.finance_cout_total"
    decimals = 2
    aggregate_key = "total_cost"
    sort_param = "cout"


class MontantSollicite(projet_columns.ProjetColumn, MoneyColumn):
    key = "montant_sollicite"
    label = "Montant sollicité (€)"
    path = "dossier_ds.demande_montant"
    decimals = 2
    aggregate_key = "total_amount_asked"
    sort_param = "montant_sollicite"


class TauxSollicite(dotation_columns.DotationColumn, PercentColumn):
    key = "taux_sollicite"
    label = "Taux sollicité (%)"
    path = "taux_de_subvention_sollicite"


class Assiette(dotation_columns.DotationColumn, MoneyColumn):
    key = "assiette"
    label = "Assiette (€)"
    path = "assiette"
    decimals = 2
    template_name = "gsl_simulation/table_cells/assiette.html"
    sort_param = "assiette"

    def other_dotation_value(self, other_dotation):
        return euro_value(other_dotation.assiette, 2)


class MontantRetenu(SimulationColumn, MoneyColumn):
    key = "montant_retenu"
    label = "Montant prévisionnel accordé (€)"
    path = "montant"
    decimals = 2
    template_name = "gsl_simulation/table_cells/montant_retenu.html"
    aggregate_key = "total_amount_granted"
    aggregate_id = "total-amount-granted"
    sort_param = "montant_previsionnel"

    def other_dotation_value(self, other_dotation):
        simu = other_dotation.last_updated_simulation_projet
        if not simu:
            return "—"
        return format_html("<b>{}</b>", euro_value(simu.montant, 2))


class Taux(SimulationColumn, PercentColumn):
    key = "taux"
    label = "Taux (%)"
    path = "taux"
    template_name = "gsl_simulation/table_cells/taux.html"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette si elle est renseignée, sinon il est calculé en fonction du coût total du projet."
    sort_param = "taux"

    def other_dotation_value(self, other_dotation):
        simu = other_dotation.last_updated_simulation_projet
        if not simu:
            return "—"
        return format_html("<b>{}</b>", percent_value(simu.taux, 2))


class Statut(SimulationColumn):
    key = "statut"
    label = "Statut"
    template_name = "gsl_simulation/table_cells/statut.html"
    sticky = StickyPosition.RIGHT_1
    td_class = "gsl-projet-table__cell--status"
    width = ColumnWidth.MIN_180

    def value(self, simu):
        return simu.get_status_display()

    def other_dotation_value(self, other_dotation):
        simu = other_dotation.last_updated_simulation_projet
        if not simu:
            return ""
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            _wrap_emoji(simu.get_status_display()),
        )


class Notification(dotation_columns.Notification):
    sort_param = "notification"

    def other_dotation_value(self, other_dotation):
        status = other_dotation.notification_status
        if not status:
            return "/"
        return render_to_string(
            "ui/components/status_badge.html",
            ui_status_badge(type=status, **{"class": "fr-badge--sm"}),
        )


class Comment1(projet_columns.Comment1):
    template_name = "gsl_simulation/table_cells/comment.html"


class Comment2(projet_columns.Comment2):
    template_name = "gsl_simulation/table_cells/comment.html"


class Comment3(projet_columns.Comment3):
    template_name = "gsl_simulation/table_cells/comment.html"


SIMULATION_TABLE_COLUMNS = (
    projet_columns.DateDepot(),
    projet_columns.Intitule(),
    projet_columns.NumeroDn(),
    projet_columns.Demandeur(),
    projet_columns.Arrondissement(),
    projet_columns.Epci(),
    projet_columns.NomDemandeur(),
    projet_columns.DotationsSollicitees(),
    projet_columns.DateDebutProjet(),
    projet_columns.DateFinProjet(),
    projet_columns.BudgetVertDemandeur(),
    projet_columns.BudgetVertInstructeur(),
    projet_columns.Cofinancements(),
    projet_columns.Zonage(),
    projet_columns.Contractualisation(),
    Dotation(),
    CoutTotal(),
    MontantSollicite(),
    TauxSollicite(),
    Assiette(),
    MontantRetenu(),
    Taux(),
    dotation_columns.Categorie(),
    projet_columns.CompletedDossier(),
    projet_columns.Priority(),
    Comment1(),
    Comment2(),
    Comment3(),
    projet_columns.AnnotationsChampLibre1(),
    projet_columns.AnnotationsChampLibre2(),
    projet_columns.AnnotationsChampLibre3(),
    projet_columns.SeuilCommissionDetr(),
    dotation_columns.AvisCommissionDetr(),
    Statut(),
    Notification(),
)


def columns_for_dotation(dotation):
    return tuple(
        column for column in SIMULATION_TABLE_COLUMNS if dotation in column.dotations
    )


class SimulationTable(Table):
    roots = {
        "simu": "",
        "enveloppe_projet": "enveloppe_projet",
        "projet": "enveloppe_projet.projet",
    }

    def other_dotations(self, simu):
        return simu.enveloppe_projet.other_dotations_in_the_same_campagne
