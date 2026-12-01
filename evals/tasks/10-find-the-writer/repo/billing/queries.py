def recent_orders(db, limit=10):
    sql = "SELECT id, total FROM orders ORDER BY created_at DESC LIMIT ?"
    return db.execute(sql, (limit,)).fetchall()


def order_count(db):
    return db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
