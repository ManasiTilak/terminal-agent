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
    discount_percent: float = 0.0

    def __post_init__(self):
        if not 0 <= self.discount_percent <= 100:
            raise ValueError("discount_percent must be between 0 and 100")
