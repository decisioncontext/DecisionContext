"""Exports for the shop owner."""


def order_lines(db):
    return db.execute(
        "SELECT orders.id, customers.name, product, amount, created_on"
        " FROM orders JOIN customers ON customers.id = customer_id ORDER BY orders.id"
    ).fetchall()
