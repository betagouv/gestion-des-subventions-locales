from dataclasses import dataclass
from operator import attrgetter

from django.utils.html import format_html

from gsl.core.columns import (
    ChoiceColumn,
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
    TextAlign,
)
from gsl.core.tables import Cell, Table
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.projet.constants import ProjetStatus


def _wrap_emoji(display_str):
    emoji, text = display_str.split(" ", 1)
    return format_html('<span aria-hidden="true">{}</span> {}', emoji, text)


class ProjetDotationColumn(dotation_columns.DotationColumn):
    td_class = "gsl-projet-table__cell--dotation"


class Dotation(ProjetDotationColumn):
    key = "dotation"
    label = "Dotation"
    path = "dotation"


class CoutTotal(projet_columns.ProjetColumn, MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet (€)"
    path = "dossier_ds.finance_cout_total"
    aggregate_key = "total_cost"
    sort_param = "cout"


class MontantSollicite(projet_columns.ProjetColumn, MoneyColumn):
    key = "montant_sollicite"
    label = "Montant sollicité (€)"
    path = "dossier_ds.demande_montant"
    aggregate_key = "total_amount_asked"
    sort_param = "montant_sollicite"


class Assiette(ProjetDotationColumn, MoneyColumn):
    key = "assiette"
    label = "Assiette (€)"
    path = "assiette"
    sort_param = "assiette"


class MontantRetenu(ProjetDotationColumn, MoneyColumn):
    key = "montant_retenu"
    label = "Montant retenu (€)"
    path = "montant_retenu"
    aggregate_key = "total_amount_granted"
    sort_param = "montant_retenu"

    def to_html(self, value):
        if value is None:
            return super().to_html(value)
        return format_html(
            '<div class="gsl-projet-table__montant-retenu">{}</div>',
            super().to_html(value),
        )


class Taux(ProjetDotationColumn, PercentColumn):
    key = "taux"
    label = "Taux de subvention (%)"
    path = "taux_retenu"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette (ou du coût total du projet si l'assiette n'est pas renseignée) et du montant retenu."
    width = ColumnWidth.MIN_105
    sort_param = "taux"


class Categorie(dotation_columns.Categorie):
    width = ColumnWidth.MIN_180


class Statut(ProjetDotationColumn, ChoiceColumn):
    key = "statut"
    label = "Statut"
    td_class = f"{ProjetDotationColumn.td_class} gsl-nowrap"
    sticky = StickyPosition.RIGHT_1
    width = ColumnWidth.MIN_140
    text_align = TextAlign.CENTER

    def value(self, enveloppe_projet):
        return ProjetStatus(enveloppe_projet.status)

    def to_html(self, value):
        if not value:
            return ""
        return format_html(
            '<span class="projet_status__{}">{}</span>',
            value.value,
            _wrap_emoji(value.label),
        )


class Notification(ProjetDotationColumn, dotation_columns.Notification):
    text_align = TextAlign.CENTER


PROJET_TABLE_COLUMNS = (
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
    Assiette(),
    MontantRetenu(),
    Taux(),
    Categorie(),
    projet_columns.CompletedDossier(),
    projet_columns.Priority(),
    projet_columns.Comment1(),
    projet_columns.Comment2(),
    projet_columns.Comment3(),
    projet_columns.AnnotationsChampLibre1(),
    projet_columns.AnnotationsChampLibre2(),
    projet_columns.AnnotationsChampLibre3(),
    Statut(),
    Notification(),
)


@dataclass(frozen=True)
class DotationCells:
    column: Column
    cells: list[Cell]
    template_name = "gsl_projet/table_cells/_dotation_cells.html"


class ProjetTable(Table):
    roots = {"projet": ""}

    def cell(self, column, projet):
        if not isinstance(column, dotation_columns.DotationColumn):
            return super().cell(column, projet)
        enveloppe_projets = sorted(
            projet.enveloppeprojet_set.all(), key=attrgetter("dotation")
        )
        cells = [
            Cell(column, column.value(enveloppe_projet))
            for enveloppe_projet in enveloppe_projets
        ]
        return DotationCells(column, cells)
