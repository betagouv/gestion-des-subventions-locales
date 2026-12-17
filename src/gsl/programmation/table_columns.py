from urllib.parse import urlencode

from django.utils.html import format_html, format_html_join

from gsl.core import table_columns as core_columns
from gsl.core.table_columns import (
    CellLink,
    Column,
    ColumnWidth,
    MoneyColumn,
    PercentColumn,
    StickyPosition,
    TextAlign,
)
from gsl.core.templatetags.gsl_filters import euro_value, percent, percent_value
from gsl.projet.table_columns import _wrap_emoji
from gsl.simulation import table_columns as simulation_columns


class Intitule(core_columns.Intitule):
    path = "enveloppe_projet.projet.dossier_ds.projet_intitule"
    link = CellLink(fr_link=True, title_from_value=True)

    def link_url(self, context):
        base = context["enveloppe_projet"].projet.get_absolute_url()
        request = context.get("request")
        if request:
            return f"{base}?{urlencode({'back': request.get_full_path()})}"
        return base


class CoutTotal(MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet (€)"
    path = "projet.dossier_ds.finance_cout_total"
    sort_param = "cout"


class MontantTauxDemandes(Column):
    key = "montant_taux_demandes"
    label = "Montant et taux demandés (€ / %)"
    text_align = TextAlign.RIGHT
    sort_param = "montant_sollicite"

    def value(self, context):
        ep = context.get("enveloppe_projet")
        montant = ep.projet.dossier_ds.demande_montant if ep else None
        taux = ep.taux_de_subvention_sollicite if ep else None
        return format_html("{}<br>{}", euro_value(montant), percent(taux, 2))


class Assiette(MoneyColumn):
    key = "assiette"
    label = "Assiette (€)"
    path = "enveloppe_projet.assiette"
    sort_param = "assiette"

    def other_dotation_value(self, context):
        return euro_value(context["other_dotation"].assiette, 2)


class MontantRetenu(MoneyColumn):
    key = "montant_retenu"
    label = "Montant prévisionnel accordé (€)"
    sort_param = "montant"

    def value(self, context):
        ep = context.get("enveloppe_projet")
        return ep.montant if ep else None

    def other_dotation_value(self, context):
        ep = context["other_dotation"]
        return euro_value(ep.montant, 2) if ep else "—"


class Taux(PercentColumn):
    key = "taux"
    label = "Taux de subvention (%)"
    path = "enveloppe_projet.taux_retenu"
    width = ColumnWidth.MIN_105
    sort_param = "taux"

    def other_dotation_value(self, context):
        ep = context["other_dotation"]
        return percent_value(ep.taux_retenu, 2) if ep else "—"


class Documents(Column):
    key = "documents"
    label = "Documents ajoutés"
    path = "enveloppe_projet.documents_summary"
    template_name = "gsl_programmation/table_cells/documents.html"
    width = ColumnWidth.MIN_105

    def other_dotation_value(self, context):
        documents = context["other_dotation"].documents_summary
        if not documents:
            return ""
        items = format_html_join("", "<li>{}</li>", ((doc,) for doc in documents))
        return format_html("<ul>{}</ul>", items)


class Statut(Column):
    key = "statut"
    label = "Statut"
    path = "enveloppe_projet.get_status_display"
    sticky = StickyPosition.RIGHT_1
    text_align = TextAlign.CENTER

    def to_html(self, value):
        return _wrap_emoji(value)

    def other_dotation_value(self, context):
        ep = context["other_dotation"]
        if not ep:
            return ""
        return format_html(
            '<div class="gsl-projet-table__status">{}</div>',
            _wrap_emoji(ep.get_status_display()),
        )


PROGRAMMATION_TABLE_COLUMNS = (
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
    CoutTotal(),
    MontantTauxDemandes(),
    Assiette(),
    MontantRetenu(),
    Taux(),
    core_columns.Categorie(),
    core_columns.CompletedDossier(),
    core_columns.Priority(),
    Documents(),
    core_columns.Comment1(),
    core_columns.Comment2(),
    core_columns.Comment3(),
    core_columns.AnnotationsChampLibre1(),
    core_columns.AnnotationsChampLibre2(),
    core_columns.AnnotationsChampLibre3(),
    Statut(),
    simulation_columns.Notification(),
)
