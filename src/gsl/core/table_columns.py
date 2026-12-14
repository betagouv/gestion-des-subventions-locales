from dataclasses import dataclass
from enum import Enum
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


class StickyPosition(Enum):
    LEFT_1 = "left-1"
    LEFT_2 = "left-2"
    LEFT_3 = "left-3"
    RIGHT_1 = "right-1"
    RIGHT_2 = "right-2"


class TextAlign(Enum):
    LEFT = "left"
    RIGHT = "right"
    CENTER = "center"


class ColumnWidth(Enum):
    MIN_105 = "gsl-col--105px-min"
    MIN_140 = "gsl-col--140px-min"
    MIN_180 = "gsl-col--180px-min"


COMMON_CELL_TEMPLATE = "gsl_core/table_cells/_common_cell.html"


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

    template_name: str = ""
    link: Optional[CellLink] = None
    export: bool = True
    dotations: frozenset[Dotation] = frozenset(Dotation)

    # The row template loops over the projet's enveloppe_projets
    per_dotation: bool = False

    text_align: Optional[TextAlign] = None
    max_3_lines: bool = False
    linebreaks: bool = False
    width: Optional[ColumnWidth] = None

    hideable: bool = True
    displayed_by_default: bool = True

    sticky: Optional[StickyPosition] = None
    aggregate_key: Optional[str] = None
    aggregate_id: Optional[str] = None
    header_template_name: Optional[str] = None
    header_help_text: Optional[str] = None

    # Name of the `?order=` GET param (e.g., "date", "cout")
    sort_param: Optional[str] = None

    @cached_property
    def _variable(self) -> Variable:
        return Variable(self.path)

    def value(self, context):
        return self._variable.resolve(context)

    def format(self, value):
        return value

    def link_url(self, context) -> Optional[str]:
        return None

    def other_dotation_value(self, context):
        return None

    @property
    def resolved_template_name(self) -> str:
        return self.template_name or COMMON_CELL_TEMPLATE

    @property
    def css_key(self) -> str:
        return self.key.replace("_", "-")

    @property
    def css_class(self) -> str:
        return f"gsl-col--{self.css_key}"

    @property
    def sticky_class(self) -> str:
        if self.sticky is None:
            return ""
        return f"gsl-projet-table__sticky-{self.sticky.value}"

    @property
    def align_class(self) -> str:
        if self.text_align == TextAlign.RIGHT:
            return "gsl-money"
        if self.text_align == TextAlign.CENTER:
            return "fr-cell--center"
        return ""

    @property
    def width_class(self) -> str:
        if self.width is None:
            return ""
        return self.width.value

    @property
    def th_classes(self) -> str:
        return " ".join(
            filter(None, [self.css_class, self.sticky_class, self.width_class])
        )

    @property
    def td_classes(self) -> str:
        return " ".join(
            filter(
                None,
                [
                    self.css_class,
                    self.sticky_class,
                    self.align_class,
                    self.width_class,
                ],
            )
        )


class MoneyColumn(Column):
    decimals = 0
    text_align = TextAlign.RIGHT

    def format(self, value):
        return euro_value(value, self.decimals)


class PercentColumn(Column):
    decimals = 2
    text_align = TextAlign.RIGHT

    def format(self, value):
        return percent_value(value, self.decimals)


class DateColumn(Column):
    text_align = TextAlign.CENTER

    def format(self, value):
        return value.strftime("%d/%m/%Y") if value else "—"


class YesNoColumn(Column):
    template_name = "gsl_core/table_cells/_yes_no_cell.html"
    text_align = TextAlign.CENTER


class ListColumn(Column):
    template_name = "gsl_core/table_cells/_list_cell.html"
    width = ColumnWidth.MIN_180


class LongTextColumn(Column):
    displayed_by_default = False
    max_3_lines = True
    linebreaks = True


class DashIfEmptyMixin:
    def format(self, value):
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


class Notification(Column):
    key = "notification"
    label = "Notification"
    template_name = "gsl_core/table_cells/notification.html"
    per_dotation = True
    sticky = StickyPosition.RIGHT_2
    text_align = TextAlign.CENTER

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

    def format(self, value):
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


class Cofinancements(Column):
    key = "cofinancements"
    label = "Co-financements sollicités"
    path = "projet.dossier_ds.cofinancements_avec_montants"
    template_name = "gsl_core/table_cells/cofinancements.html"
    displayed_by_default = False
    width = ColumnWidth.MIN_180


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
