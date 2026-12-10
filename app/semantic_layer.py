"""Stage 1 semantic layer: schema metadata + business metric definitions."""

SCHEMA_DESCRIPTION = """
Schema grounding (all tables are in PostgreSQL `public`; use only these objects):

customers — buyer directory
  customer_id (PK), full_name, email, city, created_at
products — catalog
  product_id (PK), product_name, category, unit_price, stock_qty
orders — one product per order row
  order_id (PK), customer_id (FK -> customers.customer_id), product_id (FK -> products.product_id),
  quantity, order_date, status
payments — payment records; order_id is an FK, not unique, so an order may have multiple payment rows
  payment_id (PK), order_id (FK -> orders.order_id), amount, payment_method, payment_status, paid_at

Join paths: customers 1-to-many orders; products 1-to-many orders; orders 1-to-many payments.
Join each pair only through the stated keys. Aggregate payment rows before joining to order-level aggregates
when combining revenue with order counts or quantities, to avoid multiplying order measures.
"""

RETAIL_REQUIRED_COLUMNS = {
    "customers": {"customer_id", "full_name", "city", "created_at"},
    "products": {"product_id", "product_name", "category", "unit_price", "stock_qty"},
    "orders": {"order_id", "customer_id", "product_id", "quantity", "order_date", "status"},
    "payments": {"payment_id", "order_id", "amount", "payment_method", "payment_status", "paid_at"},
}

RETAIL_TABLE_DESCRIPTIONS = {
    "customers": "Master directory of buyers.",
    "products": "Retail product catalog.",
    "orders": "One product per order row.",
    "payments": "Payment records; completed payment amounts are the configured revenue source.",
}

# These verified retail terms also help deterministic schema selection. References are
# checked against discovered metadata before they affect the selected schema context.
RETAIL_BUSINESS_TERMINOLOGY = {
    "revenue": ["public.payments.amount", "public.payments.payment_status", "public.payments.paid_at"],
    "sales amount": ["public.payments.amount", "public.payments.payment_status", "public.payments.paid_at"],
    "order count": ["public.orders.order_id", "public.orders.status", "public.orders.order_date"],
    "units sold": ["public.orders.quantity", "public.orders.status", "public.orders.order_date"],
    "product category": ["public.products.category"],
    "customer": ["public.customers.customer_id", "public.customers.full_name"],
}

RETAIL_BUSINESS_RULE_SECTIONS = {
    "revenue": """- REVENUE / SALES AMOUNT = SUM(payments.amount) WHERE payments.payment_status = 'completed'.
  Time filtering for revenue uses payments.paid_at.""",
    "order_count": "- ORDER COUNT = COUNT(*) of orders WHERE orders.status = 'completed'. Time filtering uses orders.order_date.",
    "units_sold": "- UNITS SOLD = SUM(orders.quantity) WHERE orders.status = 'completed'.",
    "last_month": """- "Last month" = the previous full calendar month:
    >= date_trunc('month', CURRENT_DATE) - INTERVAL '1 month' AND < date_trunc('month', CURRENT_DATE)""",
    "last_days": '- "Last N days" = >= CURRENT_DATE - INTERVAL \'N days\'.',
    "product_matching": """- Category/product matching for words like "shirts": products.category ILIKE 'shirts'
  (also consider products.product_name ILIKE '%shirt%').""",
    "joins": """- Joins: orders.customer_id = customers.customer_id; orders.product_id = products.product_id;
  payments.order_id = orders.order_id.""",
    "unsupported_metrics": """- The schema does not define discounts, refunds as negative revenue, margins, profit, customer lifetime value,
  inventory history, or forecasts. Do not infer these; ask for a supported measure or explain the limitation.""",
    "grain": """- Category and product revenue may be grouped through orders -> products -> payments; payment records are the
  revenue source. Order counts and units are based on orders and must not be multiplied by payment joins.""",
    "period_comparisons": "- For time comparisons, state the exact date boundaries in SQL and use the metric's own date field above.",
}

BUSINESS_RULES = "Business metric definitions:\n" + "\n".join(RETAIL_BUSINESS_RULE_SECTIONS.values())

AMBIGUITY_RULES = """
A request is AMBIGUOUS when more than one materially different SQL answer is plausible, for example:
- Undefined ranking criterion ("best customer", "top product", "most valuable"): revenue vs order count vs quantity.
- Vague metric ("sales", "performance"): revenue vs number of orders vs units sold.
- Undefined threshold ("poorly performing", "low stock", "high value") or how many to return.
- Missing time frame when the question is inherently time-based ("performing poorly", "trend", "recently").
- Missing comparison baseline when a request says only "compare this month" or similar.
- Vague recency words such as "recent orders" when no date window is defined in the conversation.
- Unresolvable references ("those customers") with no usable earlier context.

A request is CLEAR when a single metric and explicit filters are given, or when the business rules above already
define the term (e.g. "revenue" => completed payments). Do NOT ask about things the business rules settle, and
do NOT ask unnecessary questions about clear requests. Ask at most ONE question with 2-4 short options.

Mark a request unsupported when it asks for an action outside read-only analytics (such as sending email),
future prediction, or fields/metrics absent from this schema with no defensible supported interpretation. Do not
turn unsupported requests into SQL. If a prior clarification already asked the same question and the reply did
not resolve it, do not repeat that question; mark the unresolved request unsupported with a concise explanation.
"""

GENERIC_AMBIGUITY_RULES = """
A request is ambiguous when its metric, grouping, threshold, date range, comparison baseline, or reference cannot
be determined from the conversation and explicitly configured business definitions. Ask one concise question and
offer choices only when the available schema or configured terminology supports those choices. Table and column
names alone do not establish metric meaning. Do not ask about details the user already specified.
"""
