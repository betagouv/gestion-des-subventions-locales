from dataclasses import dataclass
from enum import StrEnum
from functools import cached_property
from typing import Optional

from django.template import Variable
from django.utils.html import format_html
from django.utils.timezone import localdate

from dn.sync.models import ANNUAIRE_ENTREPRISE_URL, Dossier, Dotation
from gsl.core.templatetags.gsl_filters import (
    euro_value,
    format_demandeur_nom,
    percent_value,
)
from gsl.projet.constants import NotificationStatus


class StickyPosition(StrEnum):
    LEFT_1 = "gsl-projet-table__sticky-left-1"
    LEFT_2 = "gsl-projet-table__sticky-left-2"
    LEFT_3 = "gsl-projet-table__sticky-left-3"
    RIGHT_1 = "gsl-projet-table__sticky-right-1"
    RIGHT_2 = "gsl-projet-table__sticky-right-2"


class TextAlign(StrEnum):
    RIGHT = "gsl-money"
    CENTER = "fr-cell--center"


class ColumnWidth(StrEnum):
    MIN_105 = "gsl-col--105px-min"
    MIN_140 = "gsl-col--140px-min"
    MIN_180 = "gsl-col--180px-min"


@dataclass(frozen=True)
class CellLink:
    fr_link: bool = False
    new_tab: bool = False
    nowrap: bool = False
    title: Optional[str] = None
    title_from_value: bool = False
    keep_querystring: bool = False

    @property
    def resolved_title(self) -> str:
        if not self.title:
            return ""
        if self.new_tab:
            return f"{self.title} - nouvelle fenêtre"
        return self.title

    @property
    def css_classes(self) -> str:
        parts = []
        if self.fr_link:
            parts.append("fr-link")
        if self.nowrap:
            parts.append("gsl-nowrap")
        return " ".join(parts)


class Column:
    key: str
    label: str

    # Dotted path resolved against the row context, as in a template
    path: Optional[str] = None

    template_name: str = "gsl_core/table_cells/_common_cell.html"
    link: Optional[CellLink] = None
    dotations: frozenset[Dotation] = frozenset(Dotation)

    # The row template loops over the projet's enveloppe_projets
    per_dotation: bool = False

    text_align: Optional[TextAlign] = None
    max_3_lines: bool = False
    width: Optional[ColumnWidth] = None

    hideable: bool = True
    displayed_by_default: bool = True

    sticky: Optional[StickyPosition] = None
    td_class: Optional[str] = None
    aggregate_key: Optional[str] = None
    aggregate_id: Optional[str] = None
    header_help_text: Optional[str] = None

    # Name of the `?order=` GET param (e.g., "date", "cout")
    sort_param: Optional[str] = None

    @cached_property
    def _variable(self) -> Variable:
        return Variable(self.path)

    def value(self, context):
        return self._variable.resolve(context)

    def to_html(self, value):
        return value

    def to_export(self, value):
        return value

    def link_url(self, context) -> Optional[str]:
        return None

    def other_dotation_value(self, context):
        return None

    @property
    def css_key(self) -> str:
        return self.key.replace("_", "-")

    @property
    def css_class(self) -> str:
        return f"gsl-col--{self.css_key}"

    @property
    def th_classes(self) -> str:
        return self._classes(self.sticky, self.width)

    @property
    def td_classes(self) -> str:
        return self._classes(self.sticky, self.text_align, self.width, self.td_class)

    def _classes(self, *classes) -> str:
        return " ".join(
            str(css_class) for css_class in (self.css_class, *classes) if css_class
        )


class MoneyColumn(Column):
    decimals = 0
    text_align = TextAlign.RIGHT

    def to_html(self, value):
        return euro_value(value, self.decimals)


class PercentColumn(Column):
    decimals = 2
    text_align = TextAlign.RIGHT

    def value(self, context):
        taux = super().value(context)
        return None if taux is None else round(taux, self.decimals)

    def to_html(self, value):
        return percent_value(value, self.decimals)


class DateColumn(Column):
    text_align = TextAlign.CENTER

    def to_html(self, value):
        return value.strftime("%d/%m/%Y") if value else "—"


class YesNoColumn(Column):
    template_name = "gsl_core/table_cells/_yes_no_cell.html"
    text_align = TextAlign.CENTER

    def to_export(self, value):
        if value is None:
            return None
        return "Oui" if value else "Non"


class ListColumn(Column):
    template_name = "gsl_core/table_cells/_list_cell.html"
    width = ColumnWidth.MIN_180

    def to_export(self, value):
        if value is None:
            return None
        return ", ".join(str(item) for item in value)


class ChoiceColumn(Column):
    def to_export(self, value):
        return value.label if value else None


class LongTextColumn(Column):
    template_name = "gsl_core/table_cells/_long_text_cell.html"
    displayed_by_default = False


class DashIfEmptyMixin:
    def to_html(self, value):
        return value or "-"


class Intitule(Column):
    key = "intitule"
    label = "Intitulé du projet"
    path = "projet.dossier_ds.projet_intitule"
    link = CellLink(fr_link=True, keep_querystring=True, title_from_value=True)
    hideable = False
    sticky = StickyPosition.LEFT_2

    def link_url(self, context):
        return context["row_url"]

    def other_dotation_value(self, context):
        return f"Informations pour la dotation {context['other_dotation'].dotation}"


class NumeroDn(Column):
    key = "numero_dn"
    label = "N° D.N."
    path = "projet.dossier_ds.ds_number"
    link = CellLink(
        new_tab=True, nowrap=True, title="Voir le dossier sur Démarche Numérique"
    )
    sticky = StickyPosition.LEFT_3
    sort_param = "numero_dn"

    def link_url(self, context):
        return context["projet"].dossier_ds.url_on_ds


class Demandeur(Column):
    key = "demandeur"
    label = "Demandeur"
    max_3_lines = True
    sort_param = "demandeur"

    def value(self, context):
        return format_demandeur_nom(
            context["projet"].dossier_ds.ds_demandeur.raison_sociale
        )


class Notification(ChoiceColumn):
    key = "notification"
    label = "Notification"
    template_name = "gsl_core/table_cells/notification.html"
    sticky = StickyPosition.RIGHT_2

    def value(self, context):
        status = context["enveloppe_projet"].notification_status
        return NotificationStatus(status) if status else None


def _categorie_for_enveloppe_projet(enveloppe_projet):
    if not enveloppe_projet:
        return ""
    dotation = enveloppe_projet.dotation
    dossier_ds = enveloppe_projet.projet.dossier_ds
    if dotation == "DSIL":
        categorie = getattr(dossier_ds, "demande_categorie_dsil", None)
        return categorie.label if categorie else ""
    if dotation == "DETR":
        if getattr(dossier_ds, "demande_has_categorie_detr", None) is False:
            return "Hors catégorie"
        categorie = getattr(dossier_ds, "demande_categorie_detr", None)
        return categorie.complete_label if categorie else ""
    return ""


class Categorie(Column):
    key = "categorie"
    label = "Catégorie d'opération"
    max_3_lines = True
    width = ColumnWidth.MIN_140

    def value(self, context):
        return _categorie_for_enveloppe_projet(context.get("enveloppe_projet"))

    def other_dotation_value(self, context):
        return _categorie_for_enveloppe_projet(context["other_dotation"])


class DateDepot(Column):
    key = "date_depot"
    label = "Date de dépôt"
    template_name = "gsl_core/table_cells/date_depot.html"
    sticky = StickyPosition.LEFT_1
    text_align = TextAlign.CENTER
    sort_param = "date"

    def value(self, context):
        date_depot = context["projet"].dossier_ds.ds_date_depot
        return localdate(date_depot) if date_depot else None


class DotationsSollicitees(Column):
    key = "dotations_sollicitees"
    label = "Dotations sollicitées"
    displayed_by_default = False

    def value(self, context):
        return " et ".join(context["projet"].dossier_ds.dotations_demande)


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
    sort_param = "arrondissement"

    def value(self, context):
        arrondissement = context["projet"].dossier_ds.porteur_de_projet_arrondissement
        return arrondissement.name if arrondissement else None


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

    def value(self, context):
        return [
            f"{cofinancement['nom']} : {euro_value(cofinancement['montant'])}€"
            if cofinancement["montant"]
            else cofinancement["nom"]
            for cofinancement in super().value(context)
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


class CompletedDossier(YesNoColumn):
    key = "completed_dossier"
    label = "Dossier complet"
    displayed_by_default = False
    header_help_text = "Non complet signifie que le dossier est en construction sur DN."

    def value(self, context):
        return context["projet"].dossier_ds.ds_state != Dossier.State.EN_CONSTRUCTION


class SeuilCommissionDetr(YesNoColumn):
    key = "seuil_commission_detr"
    label = "Montant demandé supérieur à 100 000€ ?"
    path = "projet.demande_montant_is_greater_than_min_montant_for_detr_commission"
    dotations = frozenset({Dotation.DETR})
    displayed_by_default = False


class AvisCommissionDetr(YesNoColumn):
    key = "avis_commission_detr"
    label = "Avis de la commission"
    path = "enveloppe_projet.detr_avis_commission"
    dotations = frozenset({Dotation.DETR})
    displayed_by_default = False


class Priority(DashIfEmptyMixin, Column):
    key = "priority"
    label = "Priorité"
    displayed_by_default = False
    text_align = TextAlign.CENTER
    sort_param = "priorite"

    def value(self, context):
        dossier_ds = context["projet"].dossier_ds
        return dossier_ds.demande_priorite_dsil_detr if dossier_ds else None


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
