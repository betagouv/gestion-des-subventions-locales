from dn.sync.models import Dotation
from gsl.core.columns import (
    ChoiceColumn,
    Column,
    ColumnWidth,
    StickyPosition,
    YesNoColumn,
)
from gsl.projet.constants import NotificationStatus


class DotationColumn(Column):
    root = "enveloppe_projet"


class Notification(DotationColumn, ChoiceColumn):
    key = "notification"
    label = "Notification"
    template_name = "gsl_core/table_cells/notification.html"
    sticky = StickyPosition.RIGHT_2

    def value(self, enveloppe_projet):
        status = enveloppe_projet.notification_status
        return NotificationStatus(status) if status else None


def _categorie_for_enveloppe_projet(enveloppe_projet):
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


class Categorie(DotationColumn):
    key = "categorie"
    label = "Catégorie d'opération"
    max_3_lines = True
    width = ColumnWidth.MIN_140

    def value(self, enveloppe_projet):
        return _categorie_for_enveloppe_projet(enveloppe_projet)

    def other_dotation_value(self, other_dotation):
        return _categorie_for_enveloppe_projet(other_dotation)


class AvisCommissionDetr(DotationColumn, YesNoColumn):
    key = "avis_commission_detr"
    label = "Avis de la commission"
    path = "detr_avis_commission"
    dotations = frozenset({Dotation.DETR})
    displayed_by_default = False
