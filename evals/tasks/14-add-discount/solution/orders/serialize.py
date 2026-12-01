from orders.models import Item, Order


def to_dict(order):
    return {
        "id": order.id,
        "items": [{"sku": i.sku, "price": i.price, "qty": i.qty} for i in order.items],
        "discount_percent": order.discount_percent,
    }


def from_dict(data):
    return Order(
        id=data["id"],
        items=[Item(**i) for i in data["items"]],
        discount_percent=data.get("discount_percent", 0.0),
    )
