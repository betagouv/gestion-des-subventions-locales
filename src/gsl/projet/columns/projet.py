from django.utils.html import format_html

from dn.sync.models import ANNUAIRE_ENTREPRISE_URL, Dossier, Dotation
from gsl.core.columns import (
    CellLink,
    Column,
    ColumnWidth,
    DashIfEmptyMixin,
    DateColumn,
    ListColumn,
    LongTextColumn,
    MoneyColumn,
    StickyPosition,
    TextAlign,
    YesNoColumn,
)
from gsl.core.templatetags.gsl_filters import euro_value, format_demandeur_nom


class Intitule(Column):
    key = "intitule"
    label = "Intitulé du projet"
    path = "projet.dossier_ds.projet_intitule"
    link = CellLink(fr_link=True, back=True, title_from_value=True)
    hideable = False
    sticky = StickyPosition.LEFT_2

    def link_url(self, projet):
        return projet.get_absolute_url()

    def other_dotation_value(self, other_dotation):
        return f"Informations pour la dotation {other_dotation.dotation}"


class NumeroDn(Column):
    key = "numero_dn"
    label = "N° D.N."
    path = "projet.dossier_ds.ds_number"
    link = CellLink(
        new_tab=True, nowrap=True, title="Voir le dossier sur Démarche Numérique"
    )
    sticky = StickyPosition.LEFT_3
    sort_param = "numero_dn"

    def link_url(self, projet):
        return projet.dossier_ds.url_on_ds


class Demandeur(Column):
    key = "demandeur"
    label = "Demandeur"
    max_3_lines = True
    path = "projet.dossier_ds.ds_demandeur.raison_sociale"
    sort_param = "demandeur"

    def value(self, projet):
        return format_demandeur_nom(super().value(projet))


class DateDepot(DateColumn):
    key = "date_depot"
    label = "Date de dépôt"
    sticky = StickyPosition.LEFT_1
    path = "projet.dossier_ds.ds_date_depot"
    sort_param = "date"


class DotationsSollicitees(Column):
    key = "dotations_sollicitees"
    label = "Dotations sollicitées"
    path = "projet.dossier_ds.dotations_demande"
    displayed_by_default = False

    def value(self, projet):
        return " et ".join(super().value(projet))


class DateDebutProjet(DateColumn):
    key = "date_debut_projet"
    label = "Date de commencement de l'opération"
    path = "projet.dossier_ds.date_debut"
    displayed_by_default = False
    sort_param = "date_debut"


class DateFinProjet(DateColumn):
    key = "date_achevement"
    label = "Date prévisionnelle d'achèvement de l'opération"
    path = "projet.dossier_ds.date_achevement"
    displayed_by_default = False
    sort_param = "date_fin"


class Arrondissement(DashIfEmptyMixin, Column):
    key = "arrondissement"
    label = "Arrondissement"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    path = "projet.dossier_ds.porteur_de_projet_arrondissement.name"
    sort_param = "arrondissement"

    def value(self, projet):
        if projet.dossier_ds.porteur_de_projet_arrondissement is None:
            return None
        return super().value(projet)


class Epci(Column):
    key = "epci"
    label = "EPCI"
    path = "projet.dossier_ds.porteur_de_projet_epci"
    displayed_by_default = False
    width = ColumnWidth.MIN_140
    sort_param = "epci"

    def to_html(self, value):
        if not value:
            return "-"
        parts = value.split(" - ", 1)
        if len(parts) == 2:
            code, name = parts
            url = f"{ANNUAIRE_ENTREPRISE_URL}{code}"
            return format_html(
                '<a href="{}" target="_blank" rel="noreferrer noopener">{}</a>',
                url,
                name,
            )
        return value


class NomDemandeur(Column):
    key = "nom_demandeur"
    label = "Nom du demandeur"
    path = "projet.dossier_ds.porteur_fullname"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    sort_param = "nom_demandeur"


class BudgetVertDemandeur(YesNoColumn):
    key = "budget_vert_demandeur"
    label = "Budget vert (demandeur)"
    path = "projet.dossier_ds.environnement_transition_eco"
    displayed_by_default = False


class BudgetVertInstructeur(YesNoColumn):
    key = "budget_vert_instructeur"
    label = "Budget vert (instructeur)"
    path = "projet.is_budget_vert"
    displayed_by_default = False


class Cofinancements(ListColumn):
    key = "cofinancements"
    label = "Co-financements sollicités"
    path = "projet.dossier_ds.cofinancements_avec_montants"
    displayed_by_default = False

    def value(self, projet):
        return [
            f"{cofinancement['nom']} : {euro_value(cofinancement['montant'])}€"
            if cofinancement["montant"]
            else cofinancement["nom"]
            for cofinancement in super().value(projet)
        ]


class Zonage(ListColumn):
    key = "zonage"
    label = "Zonage"
    path = "projet.dossier_ds.zonages"
    displayed_by_default = False


class Contractualisation(ListColumn):
    key = "contractualisation"
    label = "Contractualisation"
    path = "projet.dossier_ds.contractualisations"
    displayed_by_default = False


class CoutTotal(MoneyColumn):
    key = "cout_total"
    label = "Coût total du projet\u202f(€)"
    path = "projet.dossier_ds.finance_cout_total"
    decimals = 2
    aggregate_key = "total_cost"
    sort_param = "cout"


class MontantSollicite(MoneyColumn):
    key = "montant_sollicite"
    label = "Montant sollicité\u202f(€)"
    path = "projet.dossier_ds.demande_montant"
    decimals = 2
    aggregate_key = "total_amount_asked"
    sort_param = "montant_sollicite"


class CompletedDossier(YesNoColumn):
    key = "completed_dossier"
    label = "Dossier complet"
    path = "projet.dossier_ds.ds_state"
    displayed_by_default = False
    header_help_text = "Non complet signifie que le dossier est en construction sur DN."

    def value(self, projet):
        return super().value(projet) != Dossier.State.EN_CONSTRUCTION


class SeuilCommissionDetr(YesNoColumn):
    key = "seuil_commission_detr"
    label = "Montant demandé supérieur à 100 000€ ?"
    path = "projet.demande_montant_is_greater_than_min_montant_for_detr_commission"
    dotations = frozenset({Dotation.DETR})
    displayed_by_default = False


class Priority(DashIfEmptyMixin, Column):
    key = "priority"
    label = "Priorité"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    path = "projet.dossier_ds.demande_priorite_dsil_detr"
    sort_param = "priorite"


class Comment1(LongTextColumn):
    key = "comment_1"
    label = "Commentaire 1"
    path = "projet.comment_1"


class Comment2(LongTextColumn):
    key = "comment_2"
    label = "Commentaire 2"
    path = "projet.comment_2"


class Comment3(LongTextColumn):
    key = "comment_3"
    label = "Commentaire 3"
    path = "projet.comment_3"


class AnnotationsChampLibre1(LongTextColumn):
    key = "annotations_champ_libre_1"
    label = "Annotations DN 1"
    path = "projet.dossier_ds.annotations_champ_libre_1"


class AnnotationsChampLibre2(LongTextColumn):
    key = "annotations_champ_libre_2"
    label = "Annotations DN 2"
    path = "projet.dossier_ds.annotations_champ_libre_2"


class AnnotationsChampLibre3(LongTextColumn):
    key = "annotations_champ_libre_3"
    label = "Annotations DN 3"
    path = "projet.dossier_ds.annotations_champ_libre_3"
