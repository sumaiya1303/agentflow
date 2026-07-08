import contextvars
import functools
import inspect
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional, TypeVar

from utils.circuit_breaker import is_degraded_chat_response

T = TypeVar("T")

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "trace_log.db"
OUTPUT_SUMMARY_MAX_CHARS = 200

# Holds the run_id shared by every agent invoked during one pipeline run, so
# researcher/analyst/reporter rows for the same user request can be joined
# later even though each agent is called from a separate function.
_current_run_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "_current_run_id", default=None
)


def init_db() -> None:
    """
    Create the trace log SQLite file and table if they do not already exist.

    Called at import time so every agent call has somewhere to log to, even
    on a fresh checkout where backend/data/trace_log.db has never been created.
    """
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_trace (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                company_name TEXT NOT NULL,
                step_started_at TEXT NOT NULL,
                step_completed_at TEXT NOT NULL,
                duration_seconds REAL NOT NULL,
                status TEXT NOT NULL,
                output_summary TEXT NOT NULL
            )
            """
        )
        connection.commit()


@contextmanager
def start_pipeline_run(company_name: str) -> Iterator[str]:
    """
    Open a shared run_id for one full company analysis request.

    The pipeline wraps its researcher -> analyst -> reporter invocation in this
    context manager so all three agents' trace rows share one run_id and can
    be joined together later, without changing any agent's function signature.
    """
    run_id = uuid.uuid4().hex
    token = _current_run_id.set(run_id)
    try:
        yield run_id
    finally:
        _current_run_id.reset(token)


def _insert_trace_row(
    run_id: str,
    agent_name: str,
    company_name: str,
    started_at: datetime,
    completed_at: datetime,
    duration_seconds: float,
    status: str,
    output_summary: str,
) -> None:
    """
    Write one agent-step row to the SQLite trace log.

    A fresh connection is opened per write instead of sharing one long-lived
    connection, since FastAPI can serve concurrent requests and sqlite3
    connections are not safe to share across threads.
    """
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute(
            """
            INSERT INTO agent_trace (
                run_id, agent_name, company_name,
                step_started_at, step_completed_at, duration_seconds,
                status, output_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                agent_name,
                company_name,
                started_at.isoformat(),
                completed_at.isoformat(),
                duration_seconds,
                status,
                output_summary,
            ),
        )
        connection.commit()


def _resolve_company_name(func: Callable[..., T], args: tuple, kwargs: dict) -> str:
    """
    Read the company_name argument out of a wrapped agent call.

    Every agent function (run_researcher, run_analyst, run_reporter) takes
    company_name as a parameter, so binding the call signature finds it
    regardless of whether the caller passed it positionally or by keyword.
    """
    bound = inspect.signature(func).bind(*args, **kwargs)
    bound.apply_defaults()
    return str(bound.arguments.get("company_name", ""))


def trace_agent_step(agent_name: str) -> Callable[[Callable[..., str]], Callable[..., str]]:
    """
    Wrap an agent function so every call is timed and logged to SQLite.

    This decorator sits around run_researcher/run_analyst/run_reporter without
    touching their bodies, return values, or public signatures. It records
    "success" for normal output, "degraded" when the Phase 12 circuit breaker
    returned a fallback response, and "failed" if the call raised outright.
    """

    def decorator(func: Callable[..., str]) -> Callable[..., str]:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> str:
            """
            Run the wrapped agent call once, logging exactly one trace row.

            The run_id comes from an active start_pipeline_run() context when
            called through the pipeline, or a fresh one when the agent is
            called standalone (e.g. the /research endpoint or direct tests).
            """
            company_name = _resolve_company_name(func, args, kwargs)
            run_id = _current_run_id.get() or uuid.uuid4().hex

            started_at = datetime.now(timezone.utc)
            start_clock = time.perf_counter()

            try:
                output = func(*args, **kwargs)
            except Exception:
                completed_at = datetime.now(timezone.utc)
                duration_seconds = time.perf_counter() - start_clock
                _insert_trace_row(
                    run_id, agent_name, company_name,
                    started_at, completed_at, duration_seconds,
                    "failed", "",
                )
                raise

            completed_at = datetime.now(timezone.utc)
            duration_seconds = time.perf_counter() - start_clock
            status = "degraded" if is_degraded_chat_response(output) else "success"
            _insert_trace_row(
                run_id, agent_name, company_name,
                started_at, completed_at, duration_seconds,
                status, output[:OUTPUT_SUMMARY_MAX_CHARS],
            )
            return output

        return wrapper

    return decorator


init_db()
