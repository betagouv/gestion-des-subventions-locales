from dataclasses import dataclass
from functools import cached_property
from typing import Any, Optional

import tablib

from gsl.core.columns import Column

OTHER_DOTATION_LABEL = "Autre dotation"


@dataclass(frozen=True)
class Header:
    column: Column
    orderable: bool
    current_order: str

    @property
    def aria_sort(self):
        if self.current_order == self.column.key:
            return "ascending"
        if self.current_order == f"-{self.column.key}":
            return "descending"
        return "none"

    @property
    def next_order(self):
        """The `order` param value next in the asc -> desc -> none cycle."""
        if self.current_order == self.column.key:
            return f"-{self.column.key}"
        if self.current_order == f"-{self.column.key}":
            return ""
        return self.column.key


@dataclass(frozen=True)
class Cell:
    column: Column
    value: Any
    url: Optional[str] = None
    editable: bool = False
    rowspan: int = 1
    # Text shown instead of the column value, in a cell holding no value
    placeholder: Optional[str] = None

    @property
    def html(self):
        return self.column.to_html(self.value)

    @property
    def template_name(self):
        if self.editable and self.column.edit_template_name:
            return self.column.edit_template_name
        return self.column.template_name


def _cell(column, root, editable, rowspan=1):
    if root is None:
        return Cell(column, None, rowspan=rowspan)
    return Cell(column, column.value(root), column.link_url(root), editable, rowspan)


@dataclass(frozen=True)
class RowDotation:
    """A dotation of the row's projet; `other` marks a read-only one shown for
    reference under the dotation the table lists."""

    enveloppe_projet: Any
    simulation_projet: Any = None
    other: bool = False


class Row:
    def __init__(self, columns, projet, dotations):
        self.columns = columns
        self.projet = projet
        self.dotations = dotations

    def cell(self, dotation, column):
        if column.root == "projet":
            return self.projet_cells[column]
        return _cell(column, getattr(dotation, column.root), not dotation.other)

    @cached_property
    def lines(self):
        """Each dotation with its cells, the spanning projet ones only on the
        first."""
        return [
            (dotation, self._line_cells(dotation, first=index == 0))
            for index, dotation in enumerate(self.dotations)
        ]

    def _line_cells(self, dotation, first):
        cells = []
        for column in self.columns:
            if column.root != "projet" or first:
                cells.append(self.cell(dotation, column))
            elif not self.spans(column):
                # The intitulé, which can't be hidden, carries the label.
                label = "" if column.hideable else OTHER_DOTATION_LABEL
                cells.append(Cell(column, None, placeholder=label))
        return cells

    def spans(self, column):
        """Whether the projet cell of `column` spans all the dotations.

        Sticky ones stay on the first dotation when an other dotation follows,
        which labels them.
        """
        return not (column.sticky and any(d.other for d in self.dotations))

    @cached_property
    def projet_cells(self):
        editable = not self.dotations[0].other
        return {
            column: _cell(
                column,
                self.projet,
                editable,
                len(self.dotations) if self.spans(column) else 1,
            )
            for column in self.columns
            if column.root == "projet"
        }


class Table:
    def __init__(self, columns):
        self.columns = tuple(columns)

    def row(self, obj) -> Row:
        raise NotImplementedError

    def rows(self, objects):
        return [self.row(obj) for obj in objects]

    def export(self, objects) -> tablib.Dataset:
        """One line per dotation listed by the table, other dotations left out."""
        dataset = tablib.Dataset(headers=[column.label for column in self.columns])
        for row in self.rows(objects):
            for dotation in row.dotations:
                if not dotation.other:
                    dataset.append(
                        [
                            column.to_export(row.cell(dotation, column).value)
                            for column in self.columns
                        ]
                    )
        return dataset
