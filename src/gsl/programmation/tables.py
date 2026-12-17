from django.utils.html import format_html, format_html_join

from gsl.core.columns import (
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
    TextAlign,
)
from gsl.core.tables import Table
from gsl.core.templatetags.gsl_filters import euro_value, percent, percent_value
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.projet.tables import _wrap_emoji
from gsl.simulation import tables as simulation_tables


class CoutTotal(projet_columns.ProjetColumn, MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet (€)"
    path = "dossier_ds.finance_cout_total"
    sort_param = "cout"


class MontantTauxDemandes(dotation_columns.DotationColumn):
    key = "montant_taux_demandes"
    label = "Montant et taux demandés (€ / %)"
    text_align = TextAlign.RIGHT
    sort_param = "montant_sollicite"

    def value(self, enveloppe_projet):
        montant = enveloppe_projet.projet.dossier_ds.demande_montant
        taux = enveloppe_projet.taux_de_subvention_sollicite
        return format_html("{}<br>{}", euro_value(montant), percent(taux, 2))


class Assiette(dotation_columns.DotationColumn, MoneyColumn):
    key = "assiette"
    label = "Assiette (€)"
    path = "assiette"
    sort_param = "assiette"

    def other_dotation_value(self, other_dotation):
        return euro_value(other_dotation.assiette, 2)


class MontantRetenu(dotation_columns.DotationColumn, MoneyColumn):
    key = "montant_retenu"
    label = "Montant prévisionnel accordé (€)"
    path = "montant"
    sort_param = "montant"

    def other_dotation_value(self, other_dotation):
        return euro_value(other_dotation.montant, 2)


class Taux(dotation_columns.DotationColumn, PercentColumn):
    key = "taux"
    label = "Taux de subvention (%)"
    path = "taux_retenu"
    width = ColumnWidth.MIN_105
    sort_param = "taux"

    def other_dotation_value(self, other_dotation):
        return percent_value(other_dotation.taux_retenu, 2)


class Documents(dotation_columns.DotationColumn):
    key = "documents"
    label = "Documents ajoutés"
    path = "documents_summary"
    template_name = "gsl_programmation/table_cells/documents.html"
    width = ColumnWidth.MIN_105

    def other_dotation_value(self, other_dotation):
        documents = other_dotation.documents_summary
        if not documents:
            return ""
        items = format_html_join("", "<li>{}</li>", ((doc,) for doc in documents))
        return format_html("<ul>{}</ul>", items)


class Statut(dotation_columns.DotationColumn):
    key = "statut"
    label = "Statut"
    sticky = StickyPosition.RIGHT_1
    text_align = TextAlign.CENTER

    def value(self, enveloppe_projet):
        return enveloppe_projet.get_status_display()

    def to_html(self, value):
        return _wrap_emoji(value)

    def other_dotation_value(self, other_dotation):
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            _wrap_emoji(other_dotation.get_status_display()),
        )


PROGRAMMATION_TABLE_COLUMNS = (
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
    CoutTotal(),
    MontantTauxDemandes(),
    Assiette(),
    MontantRetenu(),
    Taux(),
    dotation_columns.Categorie(),
    projet_columns.CompletedDossier(),
    projet_columns.Priority(),
    Documents(),
    projet_columns.Comment1(),
    projet_columns.Comment2(),
    projet_columns.Comment3(),
    projet_columns.AnnotationsChampLibre1(),
    projet_columns.AnnotationsChampLibre2(),
    projet_columns.AnnotationsChampLibre3(),
    Statut(),
    simulation_tables.Notification(),
)


class ProgrammationTable(Table):
    roots = {"enveloppe_projet": "", "projet": "projet"}

    def other_dotations(self, enveloppe_projet):
        return enveloppe_projet.other_dotations_in_the_same_campagne
