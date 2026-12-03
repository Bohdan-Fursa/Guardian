from shop.inventory import reserve
from shop.models import Order
from shop.payments import charge
from shop.pricing import order_total


class OrderError(Exception):
    pass


def place_order(order: Order, card_token: str, loyal: bool = False) -> int:
    if not order.items:
        raise OrderError("order is empty")
    if order.status != "new":
        raise OrderError("order already processed")
    total = order_total(order.items, loyal)
    for item in order.items:
        reserve(item.sku, item.quantity)
    charge(card_token, total)
    order.status = "paid"
    return total
