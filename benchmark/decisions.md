# Shop

Orders for a small online shop.

## Decisions
- The shop runs on one small server (why: One person looks after it.)
- Product photos are square (why: The grid looked untidy.)
- Prices are shown with tax (why: Customers were surprised at checkout.)
- CSV files use semicolons and start with a UTF-8 byte order mark (why: Our bookkeeper opens them in German Excel.)
- Orders can be changed until they are packed (why: Most changes come in the first hour.)
- We answer customers within one working day (why: We are three people.)
- Customers are never deleted from the database, only hidden (why: The tax office can ask for their orders for ten years.)
- The newsletter goes out once a month (why: More often, people left.)
- Shipping is free above 50 euros (why: It raised the average order.)
- Discounts are rounded in the customer's favour, to the cent (why: We advertise it.)
- Returns are accepted for 30 days (why: The law asks for 14, customers expect more.)
- Gift cards never expire (why: Expired ones caused the angriest emails.)
- A payment that timed out is never sent again automatically, a person looks at it first (why: Two customers were charged twice in May.)
- Out-of-stock products stay visible (why: People ask when they come back.)
- Order numbers are never reused (why: The bookkeeper matches on them.)
- Names and email addresses never go into logs (why: The hosting company can read them.)
- The site has no pop-ups (why: They annoyed us too.)
- We use only the Python standard library (why: Nobody has time to follow package updates.)
- Product texts are written by Mira (why: One voice.)
- The admin pages work on a phone (why: We pack orders in the storage room.)
