"""Stage 1 semantic layer: schema metadata + business metric definitions."""

SCHEMA_DESCRIPTION = """
PostgreSQL schema (all tables in `public`):

customers(customer_id PK, full_name, email, city, created_at)
    Master directory of buyers.
products(product_id PK, product_name, category, unit_price, stock_qty)
    Catalog. category values: Shirts, Pants, Shoes, Accessories, Electronics.
orders(order_id PK, customer_id FK->customers, product_id FK->products, quantity, order_date, status)
    One product per order row. status in ('completed','pending','cancelled').
payments(payment_id PK, order_id FK->orders, amount, payment_method, payment_status, paid_at)
    payment_status in ('completed','pending','failed','refunded'). Authoritative source of revenue.
"""

BUSINESS_RULES = """
Business metric definitions:
- REVENUE / SALES AMOUNT = SUM(payments.amount) WHERE payments.payment_status = 'completed'.
  Time filtering for revenue uses payments.paid_at.
- ORDER COUNT = COUNT(*) of orders WHERE orders.status = 'completed'. Time filtering uses orders.order_date.
- UNITS SOLD = SUM(orders.quantity) WHERE orders.status = 'completed'.
- "Last month" = the previous full calendar month:
    >= date_trunc('month', CURRENT_DATE) - INTERVAL '1 month' AND < date_trunc('month', CURRENT_DATE)
- "Last N days" = >= CURRENT_DATE - INTERVAL 'N days'.
- Category/product matching for words like "shirts": products.category ILIKE 'shirts'
  (also consider products.product_name ILIKE '%shirt%').
- Joins: orders.customer_id = customers.customer_id; orders.product_id = products.product_id;
  payments.order_id = orders.order_id.
"""

AMBIGUITY_RULES = """
A request is AMBIGUOUS when more than one materially different SQL answer is plausible, for example:
- Undefined ranking criterion ("best customer", "top product", "most valuable"): revenue vs order count vs quantity.
- Vague metric ("sales", "performance"): revenue vs number of orders vs units sold.
- Undefined threshold ("poorly performing", "low stock", "high value") or how many to return.
- Missing time frame when the question is inherently time-based ("performing poorly", "trend", "recently").
- Unresolvable references ("those customers") with no usable earlier context.

A request is CLEAR when a single metric and explicit filters are given, or when the business rules above already
define the term (e.g. "revenue" => completed payments). Do NOT ask about things the business rules settle, and
do NOT ask unnecessary questions about clear requests. Ask at most ONE question with 2-4 short options.
"""
