from billing.queries import order_count


def record_line_items(db, order_id, items):
    for sku, qty in items:
        db.execute(
            "INSERT INTO order_items (order_id, sku, qty) VALUES (?, ?, ?)",
            (order_id, sku, qty),
        )


def _persist(db, customer_id, total):
    cur = db.execute(
        "INSERT INTO orders (customer_id, total) VALUES (?, ?)", (customer_id, total)
    )
    return cur.lastrowid


def summary(db):
    return {"orders": order_count(db)}
