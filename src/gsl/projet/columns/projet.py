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
    StickyPosition,
    TextAlign,
    YesNoColumn,
)
from gsl.core.templatetags.gsl_filters import euro_value, format_demandeur_nom


class ProjetColumn(Column):
    root = "projet"


class Intitule(ProjetColumn):
    key = "intitule"
    label = "Intitulé du projet"
    path = "dossier_ds.projet_intitule"
    link = CellLink(fr_link=True, back=True, title_from_value=True)
    hideable = False
    sticky = StickyPosition.LEFT_2

    def link_url(self, projet):
        return projet.get_absolute_url()

    def other_dotation_value(self, other_dotation):
        return f"Informations pour la dotation {other_dotation.dotation}"


class NumeroDn(ProjetColumn):
    key = "numero_dn"
    label = "N° D.N."
    path = "dossier_ds.ds_number"
    link = CellLink(
        new_tab=True, nowrap=True, title="Voir le dossier sur Démarche Numérique"
    )
    sticky = StickyPosition.LEFT_3
    sort_param = "numero_dn"

    def link_url(self, projet):
        return projet.dossier_ds.url_on_ds


class Demandeur(ProjetColumn):
    key = "demandeur"
    label = "Demandeur"
    max_3_lines = True
    path = "dossier_ds.ds_demandeur.raison_sociale"
    sort_param = "demandeur"

    def value(self, projet):
        return format_demandeur_nom(super().value(projet))


class DateDepot(ProjetColumn, DateColumn):
    key = "date_depot"
    label = "Date de dépôt"
    sticky = StickyPosition.LEFT_1
    path = "dossier_ds.ds_date_depot"
    sort_param = "date"


class DotationsSollicitees(ProjetColumn):
    key = "dotations_sollicitees"
    label = "Dotations sollicitées"
    displayed_by_default = False

    def value(self, projet):
        return " et ".join(projet.dossier_ds.dotations_demande)


class DateDebutProjet(ProjetColumn, DateColumn):
    key = "date_debut_projet"
    label = "Date de commencement de l'opération"
    path = "dossier_ds.date_debut"
    displayed_by_default = False
    sort_param = "date_debut"


class DateFinProjet(ProjetColumn, DateColumn):
    key = "date_achevement"
    label = "Date prévisionnelle d'achèvement de l'opération"
    path = "dossier_ds.date_achevement"
    displayed_by_default = False
    sort_param = "date_fin"


class Arrondissement(DashIfEmptyMixin, ProjetColumn):
    key = "arrondissement"
    label = "Arrondissement"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    path = "dossier_ds.porteur_de_projet_arrondissement.name"
    sort_param = "arrondissement"

    def value(self, projet):
        if projet.dossier_ds.porteur_de_projet_arrondissement is None:
            return None
        return super().value(projet)


class Epci(ProjetColumn):
    key = "epci"
    label = "EPCI"
    path = "dossier_ds.porteur_de_projet_epci"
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


class NomDemandeur(ProjetColumn):
    key = "nom_demandeur"
    label = "Nom du demandeur"
    path = "dossier_ds.porteur_fullname"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    sort_param = "nom_demandeur"


class BudgetVertDemandeur(ProjetColumn, YesNoColumn):
    key = "budget_vert_demandeur"
    label = "Budget vert (demandeur)"
    path = "dossier_ds.environnement_transition_eco"
    displayed_by_default = False


class BudgetVertInstructeur(ProjetColumn, YesNoColumn):
    key = "budget_vert_instructeur"
    label = "Budget vert (instructeur)"
    path = "is_budget_vert"
    displayed_by_default = False


class Cofinancements(ProjetColumn, ListColumn):
    key = "cofinancements"
    label = "Co-financements sollicités"
    path = "dossier_ds.cofinancements_avec_montants"
    displayed_by_default = False

    def value(self, projet):
        return [
            f"{cofinancement['nom']} : {euro_value(cofinancement['montant'])}€"
            if cofinancement["montant"]
            else cofinancement["nom"]
            for cofinancement in super().value(projet)
        ]


class Zonage(ProjetColumn, ListColumn):
    key = "zonage"
    label = "Zonage"
    path = "dossier_ds.zonages"
    displayed_by_default = False


class Contractualisation(ProjetColumn, ListColumn):
    key = "contractualisation"
    label = "Contractualisation"
    path = "dossier_ds.contractualisations"
    displayed_by_default = False


class CompletedDossier(ProjetColumn, YesNoColumn):
    key = "completed_dossier"
    label = "Dossier complet"
    displayed_by_default = False
    header_help_text = "Non complet signifie que le dossier est en construction sur DN."

    def value(self, projet):
        return projet.dossier_ds.ds_state != Dossier.State.EN_CONSTRUCTION


class SeuilCommissionDetr(ProjetColumn, YesNoColumn):
    key = "seuil_commission_detr"
    label = "Montant demandé supérieur à 100 000€ ?"
    path = "demande_montant_is_greater_than_min_montant_for_detr_commission"
    dotations = frozenset({Dotation.DETR})
    displayed_by_default = False


class Priority(DashIfEmptyMixin, ProjetColumn):
    key = "priority"
    label = "Priorité"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    path = "dossier_ds.demande_priorite_dsil_detr"
    sort_param = "priorite"


class Comment1(ProjetColumn, LongTextColumn):
    key = "comment_1"
    label = "Commentaire 1"
    path = "comment_1"


class Comment2(ProjetColumn, LongTextColumn):
    key = "comment_2"
    label = "Commentaire 2"
    path = "comment_2"


class Comment3(ProjetColumn, LongTextColumn):
    key = "comment_3"
    label = "Commentaire 3"
    path = "comment_3"


class AnnotationsChampLibre1(ProjetColumn, LongTextColumn):
    key = "annotations_champ_libre_1"
    label = "Annotations DN 1"
    path = "dossier_ds.annotations_champ_libre_1"


class AnnotationsChampLibre2(ProjetColumn, LongTextColumn):
    key = "annotations_champ_libre_2"
    label = "Annotations DN 2"
    path = "dossier_ds.annotations_champ_libre_2"


class AnnotationsChampLibre3(ProjetColumn, LongTextColumn):
    key = "annotations_champ_libre_3"
    label = "Annotations DN 3"
    path = "dossier_ds.annotations_champ_libre_3"
