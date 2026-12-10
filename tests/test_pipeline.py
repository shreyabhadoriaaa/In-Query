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
            raise FakePostgresError('column "foo" does not exist')

    def run(self, sql):
        return ["customer_name", "total_revenue"], [["Priya Sharma", 1200.0]]


class FakePostgresError(RuntimeError):
    pgcode = "42703"


class FakeTransientError(RuntimeError):
    pgcode = "08006"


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
    assert r2.resolved_question and "revenue" in r2.resolved_question.lower()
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
    second_ambiguity = {**AMBIG, "clarification_question": "Which time period?"}
    llm = FakeLLM([AMBIG, second_ambiguity, RESOLVED, SQL])   # third call is forced to resolve
    p = Pipeline(llm, FakeExecutor(), SessionStore())
    assert p.handle("s", "best?").type == "clarification"
    assert p.handle("s", "dunno").type == "clarification"
    assert p.handle("s", "whatever").type == "answer"


def test_follow_up_context_includes_prior_analysis_shape_but_not_old_sql():
    llm = FakeLLM([
        RESOLVED, SQL,
        {"is_ambiguous": False, "resolved_question": "Show the top five product categories by revenue."},
        SQL,
    ])
    pipeline = Pipeline(llm, FakeExecutor(), SessionStore())
    assert pipeline.handle("s", "Show revenue by product category.").type == "answer"
    assert pipeline.handle("s", "Now only show the top five.").type == "answer"
    follow_up_prompt = llm.calls[2]
    assert "Show revenue by product category" in follow_up_prompt
    assert "total_revenue" in follow_up_prompt
    assert "rows_returned=1" in follow_up_prompt
    assert "SELECT c.full_name" not in follow_up_prompt


def test_unsupported_request_does_not_generate_or_execute_sql():
    llm = FakeLLM([{"is_ambiguous": False, "is_supported": False,
                    "reason": "I can't forecast future revenue from historical records."}])
    executor = FakeExecutor()
    response = Pipeline(llm, executor, SessionStore()).handle("s", "Forecast revenue next year.")
    assert response.type == "error"
    assert "can't forecast" in response.message
    assert not executor.explained


def test_repeated_clarification_is_not_returned_again():
    repeated = {**AMBIG, "clarification_question": "Which measure do you mean?"}
    unsupported = {"is_ambiguous": False, "is_supported": False,
                   "reason": "Please restate the request with the measure you want."}
    llm = FakeLLM([repeated, unsupported])
    from app.clarification import ClarificationEngine
    history = "ASSISTANT: [Clarification requested] Which measure do you mean? Options: revenue, orders"
    check = ClarificationEngine(llm).evaluate(history, "Not sure")
    assert not check.is_ambiguous and not check.is_supported
    assert "restate" in check.reason


def test_transient_explain_failure_is_not_sent_for_repair():
    llm = FakeLLM([RESOLVED, SQL])
    executor = FakeExecutor()
    executor.explain = lambda sql: (_ for _ in ()).throw(FakeTransientError("connection refused"))
    response = Pipeline(llm, executor, SessionStore()).handle("s", "Show revenue.")
    assert response.type == "error"
    assert len(llm.calls) == 2  # clarification call and one SQL generation, no repair generation
