def subtotal(order):
    return sum(item.price * item.qty for item in order.items)


def total(order):
    return round(subtotal(order) * (1 - order.discount_percent / 100), 2)
