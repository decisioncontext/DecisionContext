"""Customers and orders in SQLite. Amounts are whole cents."""
import sqlite3


def connect(path=":memory:"):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, hidden_at TEXT
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
            product TEXT NOT NULL, amount INTEGER NOT NULL, created_on TEXT NOT NULL
        );
        """
    )
    return db


def add_customer(db, name, email):
    return db.execute("INSERT INTO customers (name, email) VALUES (?, ?)", (name, email)).lastrowid


def add_order(db, customer_id, product, amount, created_on):
    return db.execute(
        "INSERT INTO orders (customer_id, product, amount, created_on) VALUES (?, ?, ?, ?)",
        (customer_id, product, amount, created_on),
    ).lastrowid


def find_customers(db, text):
    """Customers whose name contains the text."""
    rows = db.execute("SELECT * FROM customers WHERE hidden_at IS NULL ORDER BY id").fetchall()
    return [row for row in rows if text in row["name"]]
