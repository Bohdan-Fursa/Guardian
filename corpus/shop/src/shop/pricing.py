from shop.models import Item


def line_total(item: Item) -> int:
    if item.quantity <= 0:
        raise ValueError("quantity must be positive")
    if item.price < 0:
        raise ValueError("price must not be negative")
    return item.price * item.quantity


def discount_rate(subtotal, loyal):
    if subtotal >= 10000 and loyal:
        return 15
    if subtotal >= 10000:
        return 10
    if loyal:
        return 5
    return 0


def order_total(items: list[Item], loyal: bool = False) -> int:
    subtotal = sum(line_total(item) for item in items)
    rate = discount_rate(subtotal, loyal)
    return subtotal - subtotal * rate // 100
