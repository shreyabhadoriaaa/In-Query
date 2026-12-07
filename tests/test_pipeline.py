"""Pipeline tests with a scripted fake LLM and fake executor (no network / DB needed)."""
from app.pipeline import Pipeline
from app.session import SessionStore


class FakeLLM:
    def __init__(self, scripted):
        self.scripted = list(scripted)
        self.calls = []

    def complete_json(self, system, user):
        self.calls.append(user)
        return self.scripted.pop(0)

    def complete_text(self, system, user):
        return "The top customer by revenue was Priya Sharma with 1,200."


class FakeExecutor:
    def __init__(self, fail_explain_times=0):
        self.fail = fail_explain_times
        self.explained = []

    def explain(self, sql):
        self.explained.append(sql)
        if self.fail > 0:
            self.fail -= 1
            raise RuntimeError('column "foo" does not exist')

    def run(self, sql):
        return ["customer_name", "total_revenue"], [["Priya Sharma", 1200.0]]


AMBIG = {"is_ambiguous": True, "ambiguity_type": "metric", "clarification_question": "Define best?",
         "options": ["revenue", "orders", "quantity"]}
RESOLVED = {"is_ambiguous": False,
            "resolved_question": "Top customer by revenue (completed payments) in the previous calendar month"}
SQL = {"sql": "SELECT c.full_name AS customer_name, SUM(p.amount) AS total_revenue FROM payments p "
              "JOIN orders o ON o.order_id=p.order_id JOIN customers c ON c.customer_id=o.customer_id "
              "WHERE p.payment_status='completed' GROUP BY c.full_name ORDER BY 2 DESC LIMIT 1",
       "explanation": "Top customer by revenue"}


def test_clarify_then_answer():
    llm = FakeLLM([AMBIG, RESOLVED, SQL])
    p = Pipeline(llm, FakeExecutor(), SessionStore())
    r1 = p.handle("s", "Show me the best customer from last month.")
    assert r1.type == "clarification" and r1.options == ["revenue", "orders", "quantity"]
    r2 = p.handle("s", "Based on revenue.")
    assert r2.type == "answer" and r2.sql and r2.rows[0][0] == "Priya Sharma"
    # second engine call must see the earlier turn (multi-turn memory)
    assert "best customer" in llm.calls[1]


def test_clear_question_skips_clarification():
    llm = FakeLLM([{"is_ambiguous": False, "resolved_question": "count customers who bought shirts"},
                   {"sql": "SELECT COUNT(DISTINCT o.customer_id) AS n FROM orders o JOIN products pr "
                           "ON pr.product_id=o.product_id WHERE pr.category ILIKE 'shirts'"}])
    r = Pipeline(llm, FakeExecutor(), SessionStore()).handle("s", "How many customers bought shirts?")
    assert r.type == "answer"


def test_sql_repair_loop():
    bad = {"sql": "SELECT foo FROM customers"}
    llm = FakeLLM([RESOLVED, bad, SQL])
    ex = FakeExecutor(fail_explain_times=1)
    r = Pipeline(llm, ex, SessionStore()).handle("s", "x")
    assert r.type == "answer" and len(ex.explained) == 2


def test_unsafe_sql_blocked():
    llm = FakeLLM([RESOLVED, {"sql": "DROP TABLE customers"}])
    r = Pipeline(llm, FakeExecutor(), SessionStore()).handle("s", "x")
    assert r.type == "error"


def test_clarification_round_cap():
    llm = FakeLLM([AMBIG, AMBIG, RESOLVED, SQL])   # third call is forced to resolve
    p = Pipeline(llm, FakeExecutor(), SessionStore())
    assert p.handle("s", "best?").type == "clarification"
    assert p.handle("s", "dunno").type == "clarification"
    assert p.handle("s", "whatever").type == "answer"
