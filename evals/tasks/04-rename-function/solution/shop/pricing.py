TAX_RATE = 0.2


def compute_total(lines, tax_rate=TAX_RATE):
    """Total price of (unit_price, quantity) lines, including tax, rounded to cents."""
    subtotal = sum(price * qty for price, qty in lines)
    return round(subtotal * (1 + tax_rate), 2)
