from billing import ledger


def place_order(db, customer_id, items, prices):
    total = sum(prices[sku] * qty for sku, qty in items)
    order_id = ledger._persist(db, customer_id, total)
    ledger.record_line_items(db, order_id, items)
    return order_id
