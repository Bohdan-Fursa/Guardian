from dataclasses import dataclass, field


@dataclass
class Item:
    sku: str
    price: int
    quantity: int


@dataclass
class Order:
    customer_id: str
    items: list[Item] = field(default_factory=list)
    status: str = "new"
