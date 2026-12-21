from django.utils.html import format_html

from gsl.core.columns import (
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
)
from gsl.core.templatetags.gsl_filters import euro_value, percent_value
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.simulation.models import SimulationProjet


class DotationsProjet(Column):
    key = "dotation"
    label = "Dotation"
    path = "projet.dotations"

    def value(self, projet):
        return " et ".join(super().value(projet))


class Assiette(dotation_columns.Assiette):
    template_name = "gsl_simulation/table_cells/assiette.html"


class MontantSimule(MoneyColumn):
    key = "montant_retenu"
    label = "Montant prévisionnel accordé\u202f(€)"
    path = "simulation_projet.montant"
    decimals = 2
    template_name = "gsl_simulation/table_cells/montant_retenu.html"
    aggregate_key = "total_amount_granted"
    aggregate_id = "total-amount-granted"
    sort_param = "montant_previsionnel"

    def other_dotation_value(self, other_dotation):
        simulation_projet = other_dotation.last_updated_simulation_projet
        if not simulation_projet:
            return "—"
        return format_html("<b>{}</b>", euro_value(simulation_projet.montant, 2))


class TauxSimule(PercentColumn):
    key = "taux"
    label = "Taux (%)"
    path = "simulation_projet.taux"
    template_name = "gsl_simulation/table_cells/taux.html"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette si elle est renseignée, sinon il est calculé en fonction du coût total du projet."
    sort_param = "taux"

    def other_dotation_value(self, other_dotation):
        simulation_projet = other_dotation.last_updated_simulation_projet
        if not simulation_projet:
            return "—"
        return format_html("<b>{}</b>", percent_value(simulation_projet.taux, 2))


class StatutSimulation(Column):
    key = "statut"
    label = "Statut"
    path = "simulation_projet.status"
    template_name = "gsl_simulation/table_cells/statut.html"
    sticky = StickyPosition.RIGHT_1
    td_class = "gsl-projet-table__cell--status"
    width = ColumnWidth.MIN_180

    def value(self, simulation_projet):
        return dict(SimulationProjet.STATUS_CHOICES)[super().value(simulation_projet)]

    def other_dotation_value(self, other_dotation):
        simulation_projet = other_dotation.last_updated_simulation_projet
        if not simulation_projet:
            return ""
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            dotation_columns.wrap_emoji(simulation_projet.get_status_display()),
        )


class Notification(dotation_columns.Notification):
    sort_param = "notification"


class Comment1(projet_columns.Comment1):
    template_name = "gsl_simulation/table_cells/comment.html"


class Comment2(projet_columns.Comment2):
    template_name = "gsl_simulation/table_cells/comment.html"


class Comment3(projet_columns.Comment3):
    template_name = "gsl_simulation/table_cells/comment.html"
