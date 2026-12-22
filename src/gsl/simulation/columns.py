from django.utils.html import format_html

from gsl.core.columns import (
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
)
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.simulation.models import SimulationProjet


class Assiette(dotation_columns.Assiette):
    edit_template_name = "gsl_simulation/table_cells/assiette.html"


class MontantSimule(MoneyColumn):
    key = "montant_retenu"
    label = "Montant prévisionnel accordé\u202f(€)"
    path = "simulation_projet.montant"
    decimals = 2
    edit_template_name = "gsl_simulation/table_cells/montant_retenu.html"
    aggregate_key = "total_amount_granted"
    aggregate_id = "total-amount-granted"
    sort_param = "montant_previsionnel"


class TauxSimule(PercentColumn):
    key = "taux"
    label = "Taux (%)"
    path = "simulation_projet.taux"
    edit_template_name = "gsl_simulation/table_cells/taux.html"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette si elle est renseignée, sinon il est calculé en fonction du coût total du projet."
    sort_param = "taux"


class StatutSimulation(Column):
    key = "statut"
    label = "Statut"
    path = "simulation_projet.status"
    edit_template_name = "gsl_simulation/table_cells/statut.html"
    sticky = StickyPosition.RIGHT_1
    td_class = "gsl-projet-table__cell--status"
    width = ColumnWidth.MIN_180

    def value(self, simulation_projet):
        return dict(SimulationProjet.STATUS_CHOICES)[super().value(simulation_projet)]

    def to_html(self, value):
        if not value:
            return ""
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            dotation_columns.wrap_emoji(value),
        )


class Notification(dotation_columns.Notification):
    sort_param = "notification"


class Comment1(projet_columns.Comment1):
    edit_template_name = "gsl_simulation/table_cells/comment.html"


class Comment2(projet_columns.Comment2):
    edit_template_name = "gsl_simulation/table_cells/comment.html"


class Comment3(projet_columns.Comment3):
    edit_template_name = "gsl_simulation/table_cells/comment.html"
