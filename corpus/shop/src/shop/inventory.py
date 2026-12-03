STOCK: dict[str, int] = {}


def reserve(sku: str, quantity: int) -> None:
    available = STOCK.get(sku, 0)
    if quantity > available:
        raise LookupError(f"insufficient stock for {sku}")
    STOCK[sku] = available - quantity


def restock(sku, quantity):
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    STOCK[sku] = STOCK.get(sku, 0) + quantity
