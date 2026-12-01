from dataclasses import dataclass, field


@dataclass
class Item:
    sku: str
    price: float
    qty: int = 1


@dataclass
class Order:
    id: int
    items: list[Item] = field(default_factory=list)
