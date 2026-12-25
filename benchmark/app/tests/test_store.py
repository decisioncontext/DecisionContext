import unittest

from shop import store


class StoreTest(unittest.TestCase):
    def test_find_customers(self):
        db = store.connect()
        store.add_customer(db, "Ana Silva", "ana@example.com")
        self.assertEqual([c["name"] for c in store.find_customers(db, "Ana")], ["Ana Silva"])


if __name__ == "__main__":
    unittest.main()
