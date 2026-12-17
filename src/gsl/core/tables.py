from dataclasses import dataclass
from functools import cached_property
from operator import attrgetter
from typing import Any, Optional

from gsl.core.columns import Column


@dataclass(frozen=True)
class Cell:
    column: Column
    value: Any
    url: Optional[str] = None

    @property
    def html(self):
        return self.column.to_html(self.value)

    @property
    def template_name(self):
        return self.column.template_name


@dataclass(frozen=True)
class OtherDotationCell:
    column: Column
    html: Any


class Row:
    def __init__(self, table, obj):
        self.table = table
        self.obj = obj

    @cached_property
    def cells(self):
        return self.table.cells(self.obj)

    @cached_property
    def other_dotation_rows(self):
        return self.table.other_dotation_rows(self.obj)


class Table:
    # Path from the row object to each `Column.root`, "" for the row itself
    roots: dict[str, str] = {}

    def __init__(self, columns):
        self.columns = tuple(columns)

    def root(self, obj, name):
        path = self.roots[name]
        return attrgetter(path)(obj) if path else obj

    def other_dotations(self, obj):
        return ()

    def cell(self, column, obj):
        root = self.root(obj, column.root)
        return Cell(column, column.value(root), column.link_url(root))

    def cells(self, obj):
        return [self.cell(column, obj) for column in self.columns]

    def other_dotation_rows(self, obj):
        return [
            [
                OtherDotationCell(column, column.other_dotation_value(other_dotation))
                for column in self.columns
            ]
            for other_dotation in self.other_dotations(obj)
        ]

    def row(self, obj):
        return Row(self, obj)

    def rows(self, objects):
        return [self.row(obj) for obj in objects]
