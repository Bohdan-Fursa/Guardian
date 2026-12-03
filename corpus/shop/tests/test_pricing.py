import pytest

from shop.models import Item
from shop.pricing import discount_rate, order_total


def test_order_total_applies_bulk_discount():
    items = [Item("a", 1000, 10)]
    assert order_total(items) == 9000


def test_loyal_discount():
    assert discount_rate(100, True) == 5


def test_rejects_negative_price():
    with pytest.raises(ValueError):
        order_total([Item("a", -1, 1)])
