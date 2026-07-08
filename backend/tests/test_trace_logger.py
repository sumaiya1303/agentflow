import sqlite3

import pytest

from utils import trace_logger
from utils.circuit_breaker import build_degraded_chat_response


@pytest.fixture
def isolated_trace_db(tmp_path, monkeypatch):
    """
    Point the trace logger at a throwaway SQLite file for one test.

    Tests must never write into the real backend/data/trace_log.db, so each
    test gets its own empty database file that disappears with tmp_path.
    """
    db_path = tmp_path / "test_trace_log.db"
    monkeypatch.setattr(trace_logger, "DB_PATH", db_path)
    trace_logger.init_db()
    return db_path


def fetch_rows(db_path, **where) -> list[dict]:
    """
    Read agent_trace rows matching simple equality filters, for assertions.

    A tiny helper keeps each test focused on behavior instead of raw SQL.
    """
    clause = " AND ".join(f"{key} = ?" for key in where)
    query = "SELECT * FROM agent_trace"
    if clause:
        query += f" WHERE {clause}"
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(query, tuple(where.values()))]


def successful_agent(company_name: str) -> str:
    """
    Simulate a normal agent call that succeeds with short output.

    Standing in for run_researcher/run_analyst/run_reporter lets these tests
    exercise the trace_agent_step decorator without needing Ollama running.
    """
    return "All good."


def degraded_agent(company_name: str) -> str:
    """
    Simulate an agent call whose Phase 12 circuit breaker fallback fired.

    Returning the real build_degraded_chat_response text is what the trace
    logger must recognize as "degraded" instead of "success".
    """
    return build_degraded_chat_response("Research analysis", company_name, "circuit open")


def long_output_agent(company_name: str) -> str:
    """
    Simulate an agent call whose real output is far longer than 200 characters.

    Used to confirm output_summary is truncated instead of stored in full.
    """
    return "x" * 300


def test_successful_call_creates_one_row_with_correct_status_and_timing(isolated_trace_db):
    """
    A successful agent call should log exactly one "success" row with timing.

    This is the baseline case: normal researcher/analyst/reporter output
    should be traced once, with a completion time no earlier than its start.
    """
    traced = trace_logger.trace_agent_step("researcher")(successful_agent)

    output = traced("Acme Corp")

    assert output == "All good."
    rows = fetch_rows(isolated_trace_db, company_name="Acme Corp")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "success"
    assert row["agent_name"] == "researcher"
    assert row["duration_seconds"] >= 0
    assert row["step_completed_at"] >= row["step_started_at"]


def test_degraded_response_logs_degraded_status(isolated_trace_db):
    """
    A circuit-breaker fallback response should be traced as "degraded".

    Phase 12's fallback text must show up in the trace like any other output,
    not be silently recorded as a normal success.
    """
    traced = trace_logger.trace_agent_step("researcher")(degraded_agent)

    traced("Beta Inc")

    rows = fetch_rows(isolated_trace_db, company_name="Beta Inc")
    assert len(rows) == 1
    assert rows[0]["status"] == "degraded"


def test_multiple_agent_calls_share_run_id_and_can_be_queried_together(isolated_trace_db):
    """
    Agent calls made inside one start_pipeline_run() share a single run_id.

    This lets researcher/analyst/reporter rows for one user request be
    joined together later, the way run_pipeline() uses it in production.
    """
    traced_researcher = trace_logger.trace_agent_step("researcher")(successful_agent)
    traced_analyst = trace_logger.trace_agent_step("analyst")(successful_agent)

    with trace_logger.start_pipeline_run("Gamma LLC") as run_id:
        traced_researcher("Gamma LLC")
        traced_analyst("Gamma LLC")

    rows = fetch_rows(isolated_trace_db, run_id=run_id)
    assert len(rows) == 2
    assert {row["agent_name"] for row in rows} == {"researcher", "analyst"}


def test_output_summary_is_truncated_to_200_chars(isolated_trace_db):
    """
    output_summary should store only the first ~200 characters of output.

    The trace log is meant to stay lightweight, so full agent text (which can
    be thousands of characters) must never be written to output_summary.
    """
    traced = trace_logger.trace_agent_step("reporter")(long_output_agent)

    traced("Delta Co")

    rows = fetch_rows(isolated_trace_db, company_name="Delta Co")
    assert len(rows) == 1
    summary = rows[0]["output_summary"]
    assert len(summary) == 200
    assert summary == "x" * 200
