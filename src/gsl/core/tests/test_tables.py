import pytest

from gsl.core.columns import Column
from gsl.core.tables import Header


class Cout(Column):
    key = "cout"
    label = "Coût"


@pytest.mark.parametrize(
    "current_order,next_order",
    [("", "cout"), ("cout", "-cout"), ("-cout", ""), ("date", "cout")],
)
def test_header_next_order_cycles_asc_desc_none(current_order, next_order):
    assert Header(Cout(), True, current_order).next_order == next_order


@pytest.mark.parametrize(
    "current_order,aria_sort",
    [("cout", "ascending"), ("-cout", "descending"), ("", "none"), ("date", "none")],
)
def test_header_aria_sort(current_order, aria_sort):
    assert Header(Cout(), True, current_order).aria_sort == aria_sort
