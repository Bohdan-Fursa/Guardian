import pytest

from shop.inventory import STOCK, reserve, restock


def test_restock_then_reserve():
    restock("b", 3)
    reserve("b", 2)
    assert STOCK["b"] == 1


def test_restock_rejects_non_positive():
    with pytest.raises(ValueError):
        restock("b", 0)
