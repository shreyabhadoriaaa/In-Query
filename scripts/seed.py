"""Create the schema, read-only role and deterministic sample data.

Usage:  python -m scripts.seed
"""
import random
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, text

from app.config import settings

ROOT = Path(__file__).resolve().parent.parent
random.seed(42)

CATALOG = {
    "Shirts": [("Classic White Shirt", 29.99), ("Blue Oxford Shirt", 39.99), ("Linen Summer Shirt", 44.50),
               ("Flannel Check Shirt", 34.00), ("Polo Shirt", 24.99), ("Denim Shirt", 49.00)],
    "Pants": [("Slim Fit Chinos", 54.00), ("Cargo Pants", 49.99), ("Straight Jeans", 59.00),
              ("Jogger Pants", 35.00), ("Formal Trousers", 64.00)],
    "Shoes": [("Running Sneakers", 89.00), ("Leather Loafers", 109.00), ("Canvas Shoes", 45.00),
              ("Hiking Boots", 139.00)],
    "Accessories": [("Leather Belt", 25.00), ("Wool Scarf", 22.00), ("Sunglasses", 79.00),
                    ("Baseball Cap", 18.00), ("Backpack", 65.00)],
    "Electronics": [("Wireless Earbuds", 59.00), ("Smart Watch", 149.00), ("Power Bank", 29.00),
                    ("Bluetooth Speaker", 49.00)],
}
FIRST = ["Aarav", "Priya", "Rohan", "Ananya", "Vikram", "Sneha", "Arjun", "Kavya", "Rahul", "Meera",
         "Karan", "Divya", "Amit", "Neha", "Sanjay", "Pooja", "Nikhil", "Isha", "Manish", "Riya"]
LAST = ["Sharma", "Patel", "Reddy", "Nair", "Gupta", "Iyer", "Singh", "Rao", "Das", "Kulkarni"]
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune", "Kolkata", "Vijayapura"]
METHODS = ["card", "upi", "netbanking", "cash_on_delivery"]


def run_sql_file(conn, path: Path):
    conn.exec_driver_sql(path.read_text())


def main():
    engine = create_engine(settings.admin_database_url)
    with engine.begin() as conn:
        run_sql_file(conn, ROOT / "db" / "schema.sql")

        for cat, items in CATALOG.items():
            for name, price in items:
                conn.execute(text("INSERT INTO products(product_name,category,unit_price,stock_qty) "
                                  "VALUES (:n,:c,:p,:s)"),
                             {"n": name, "c": cat, "p": price, "s": random.randint(10, 300)})
        n_products = sum(len(v) for v in CATALOG.values())

        now = datetime.now()
        n_customers = 120
        for i in range(n_customers):
            name = f"{random.choice(FIRST)} {random.choice(LAST)}"
            conn.execute(text("INSERT INTO customers(full_name,email,city,created_at) VALUES (:n,:e,:c,:d)"),
                         {"n": name, "e": f"user{i}@example.com", "c": random.choice(CITIES),
                          "d": now - timedelta(days=random.randint(90, 700))})

        prices = {r[0]: float(r[1]) for r in conn.execute(text("SELECT product_id, unit_price FROM products"))}
        for _ in range(2500):
            cust = random.randint(1, n_customers)
            prod = random.randint(1, n_products)
            qty = random.choice([1, 1, 1, 2, 2, 3, 4])
            odate = now - timedelta(days=random.randint(0, 150), hours=random.randint(0, 23))
            status = random.choices(["completed", "pending", "cancelled"], [0.8, 0.1, 0.1])[0]
            oid = conn.execute(text(
                "INSERT INTO orders(customer_id,product_id,quantity,order_date,status) "
                "VALUES (:c,:p,:q,:d,:s) RETURNING order_id"),
                {"c": cust, "p": prod, "q": qty, "d": odate, "s": status}).scalar_one()
            amount = round(prices[prod] * qty, 2)
            if status == "completed":
                pstatus = random.choices(["completed", "refunded"], [0.95, 0.05])[0]
            elif status == "pending":
                pstatus = "pending"
            else:
                pstatus = "failed"
            paid_at = odate + timedelta(minutes=random.randint(1, 90)) if pstatus in ("completed", "refunded") else None
            conn.execute(text(
                "INSERT INTO payments(order_id,amount,payment_method,payment_status,paid_at) "
                "VALUES (:o,:a,:m,:s,:t)"),
                {"o": oid, "a": amount, "m": random.choice(METHODS), "s": pstatus, "t": paid_at})

        run_sql_file(conn, ROOT / "db" / "readonly_role.sql")
    print("Database seeded and read-only role configured.")


if __name__ == "__main__":
    main()
