import pytest

from shop.inventory import STOCK
from shop.models import Item, Order
from shop.orders import OrderError, place_order


def test_place_order_charges_and_reserves():
    STOCK["a"] = 5
    order = Order("c1", [Item("a", 100, 2)])
    assert place_order(order, "tok_1") == 200
    assert STOCK["a"] == 3
    assert order.status == "paid"


def test_empty_order_rejected():
    with pytest.raises(OrderError):
        place_order(Order("c1"), "tok_1")
