import pytest

from gsl.core.columns import Column
from gsl.core.templatetags.gsl_filters import active_sort_label


class Cout(Column):
    key = "cout"
    label = "Coût"


class DateDepot(Column):
    key = "date"
    label = "Date de dépôt"


@pytest.fixture
def columns():
    return [Cout(), DateDepot()]


class TestActiveSortLabel:
    def test_returns_label_for_matching_column(self, columns):
        assert active_sort_label(columns, "cout") == "Coût"

    def test_returns_label_for_descending_order(self, columns):
        assert active_sort_label(columns, "-date") == "Date de dépôt"

    def test_returns_empty_when_no_order(self, columns):
        assert active_sort_label(columns, "") == ""

    def test_returns_empty_when_order_matches_no_column(self, columns):
        assert active_sort_label(columns, "unknown") == ""
