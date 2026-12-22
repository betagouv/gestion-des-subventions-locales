from dataclasses import dataclass
from functools import cached_property
from typing import Any, Optional

from gsl.core.columns import Column

OTHER_DOTATION_LABEL = "Autre dotation"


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


class RowDotation:
    """A dotation of the row's projet; `other` marks a read-only one shown for
    reference under the dotation the table lists."""

    def __init__(self, enveloppe_projet, simulation_projet=None, other=False):
        self.enveloppe_projet = enveloppe_projet
        self.simulation_projet = simulation_projet
        self.other = other
        # Set by the `Row` the dotation belongs to
        self.row = None

    @cached_property
    def cells(self):
        """Cells of the dotation, the spanning projet ones only on the first."""
        cells = []
        for column in self.row.columns:
            if column.root != "projet":
                root = getattr(self, column.root)
                cells.append(_cell(column, root, not self.other))
            elif self is self.row.dotations[0]:
                cells.append(self.row.projet_cells[column])
            elif not self.row.spans(column):
                # The intitulé, which can't be hidden, carries the label.
                label = "" if column.hideable else OTHER_DOTATION_LABEL
                cells.append(Cell(column, None, placeholder=label))
        return cells


class Row:
    def __init__(self, columns, projet, dotations):
        self.columns = columns
        self.projet = projet
        self.dotations = dotations
        for dotation in dotations:
            dotation.row = self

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
