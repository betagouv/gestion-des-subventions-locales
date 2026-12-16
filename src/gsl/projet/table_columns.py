from django.utils.html import format_html

from gsl.core import table_columns as core_columns
from gsl.core.table_columns import (
    ChoiceColumn,
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
    TextAlign,
)
from gsl.projet.constants import ProjetStatus


def _wrap_emoji(display_str):
    emoji, text = display_str.split(" ", 1)
    return format_html('<span aria-hidden="true">{}</span> {}', emoji, text)


class PerDotationMixin:
    per_dotation = True
    td_class = "gsl-projet-table__cell--dotation"


class Dotation(PerDotationMixin, Column):
    key = "dotation"
    label = "Dotation"
    path = "enveloppe_projet.dotation"


class CoutTotal(MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet (€)"
    path = "projet.dossier_ds.finance_cout_total"
    aggregate_key = "total_cost"
    sort_param = "cout"


class MontantSollicite(MoneyColumn):
    key = "montant_sollicite"
    label = "Montant sollicité (€)"
    path = "projet.dossier_ds.demande_montant"
    aggregate_key = "total_amount_asked"
    sort_param = "montant_sollicite"


class Assiette(PerDotationMixin, MoneyColumn):
    key = "assiette"
    label = "Assiette (€)"
    path = "enveloppe_projet.assiette"
    sort_param = "assiette"


class MontantRetenu(PerDotationMixin, MoneyColumn):
    key = "montant_retenu"
    label = "Montant retenu (€)"
    path = "enveloppe_projet.montant_retenu"
    aggregate_key = "total_amount_granted"
    sort_param = "montant_retenu"

    def to_html(self, value):
        if value is None:
            return super().to_html(value)
        return format_html(
            '<div class="gsl-projet-table__montant-retenu">{}</div>',
            super().to_html(value),
        )


class Taux(PerDotationMixin, PercentColumn):
    key = "taux"
    label = "Taux de subvention (%)"
    path = "enveloppe_projet.taux_retenu"
    header_help_text = "Le taux de subvention est calculé en fonction de l'assiette (ou du coût total du projet si l'assiette n'est pas renseignée) et du montant retenu."
    width = ColumnWidth.MIN_105
    sort_param = "taux"


class Categorie(core_columns.Categorie):
    per_dotation = True
    width = ColumnWidth.MIN_180


class Statut(PerDotationMixin, ChoiceColumn):
    key = "statut"
    label = "Statut"
    td_class = f"{PerDotationMixin.td_class} gsl-nowrap"
    sticky = StickyPosition.RIGHT_1
    width = ColumnWidth.MIN_140
    text_align = TextAlign.CENTER

    def value(self, context):
        ep = context.get("enveloppe_projet")
        return ProjetStatus(ep.status) if ep else None

    def to_html(self, value):
        if not value:
            return ""
        return format_html(
            '<span class="projet_status__{}">{}</span>',
            value.value,
            _wrap_emoji(value.label),
        )


class Notification(PerDotationMixin, core_columns.Notification):
    text_align = TextAlign.CENTER


PROJET_TABLE_COLUMNS = (
    core_columns.DateDepot(),
    core_columns.Intitule(),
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
    Assiette(),
    MontantRetenu(),
    Taux(),
    Categorie(),
    core_columns.CompletedDossier(),
    core_columns.Priority(),
    core_columns.Comment1(),
    core_columns.Comment2(),
    core_columns.Comment3(),
    core_columns.AnnotationsChampLibre1(),
    core_columns.AnnotationsChampLibre2(),
    core_columns.AnnotationsChampLibre3(),
    Statut(),
    Notification(),
)
