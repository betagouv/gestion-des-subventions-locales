from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from functools import cached_property
from operator import attrgetter
from typing import Optional

from django.utils.timezone import localdate

from dn.sync.models import Dotation
from gsl.core.templatetags.gsl_filters import euro_value, percent_value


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
    back: bool = False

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

    # Dotted attribute path, starting with the root the table hands to `value()`,
    # e.g. "projet.dossier_ds.ds_number"
    path: Optional[str] = None

    template_name: str = "gsl_core/table_cells/_common_cell.html"
    link: Optional[CellLink] = None
    dotations: frozenset[Dotation] = frozenset(Dotation)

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

    @property
    def root(self) -> str:
        return self.path.split(".", 1)[0]

    @cached_property
    def _getter(self):
        return attrgetter(self.path.split(".", 1)[1])

    def value(self, obj):
        return self._getter(obj)

    def to_html(self, value):
        return value

    def to_export(self, value):
        return value

    def link_url(self, obj) -> Optional[str]:
        return None

    def other_dotation_value(self, other_dotation):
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

    def value(self, obj):
        taux = super().value(obj)
        return None if taux is None else round(taux, self.decimals)

    def to_html(self, value):
        return percent_value(value, self.decimals)


class DateColumn(Column):
    text_align = TextAlign.CENTER

    def value(self, obj):
        value = super().value(obj)
        return localdate(value) if isinstance(value, datetime) else value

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
