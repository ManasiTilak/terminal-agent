def log_event(db, message):
    # Note: an "orders" mention in a string is not an insert into orders.
    db.execute("INSERT INTO audit_log (message) VALUES (?)", (f"orders: {message}",))
