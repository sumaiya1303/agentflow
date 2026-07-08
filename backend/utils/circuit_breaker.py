from datetime import datetime, timezone
import time
from typing import Any, Callable, Optional, TypeVar


T = TypeVar("T")

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half-open"
FAILURE_THRESHOLD = 3
COOLDOWN_SECONDS = 30.0


class CircuitBreaker:
    """
    Track local Ollama failures and decide when calls should be blocked.

    A circuit breaker keeps repeated model failures from cascading through the
    pipeline, while still allowing a test call after a short cooldown.
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = FAILURE_THRESHOLD,
        cooldown_seconds: float = COOLDOWN_SECONDS,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        """
        Create a circuit breaker for one kind of Ollama call.

        Chat and embedding calls use separate breaker instances because they
        exercise different local Ollama capabilities and can fail independently.
        """
        self.name = name
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.clock = clock
        self.state = CLOSED
        self.consecutive_failures = 0
        self.opened_at: Optional[float] = None
        self.half_open_in_flight = False

    def now(self) -> float:
        """
        Return the current monotonic time used for cooldown checks.

        Tests can inject a fake clock so state transitions can be verified
        without waiting for real 30-second cooldowns.
        """
        if self.clock is not None:
            return self.clock()
        return time.monotonic()

    def log_transition(self, old_state: str, new_state: str, reason: str) -> None:
        """
        Print every circuit state transition with a timestamp and reason.

        Console logs are enough for Phase 12 and can later feed the Phase 13
        SQLite trace logger without changing the breaker behavior.
        """
        timestamp = datetime.now(timezone.utc).isoformat()
        print(
            f"[CIRCUIT BREAKER] {timestamp} {self.name}: "
            f"{old_state} -> {new_state}. Reason: {reason}"
        )

    def transition_to(self, new_state: str, reason: str) -> None:
        """
        Move the circuit to a new state and log the change.

        This centralizes transition logging so every closed/open/half-open move
        is visible while debugging local Ollama availability.
        """
        old_state = self.state
        self.state = new_state
        self.log_transition(old_state, new_state, reason)

    def open_circuit(self, reason: str) -> None:
        """
        Open the circuit and start the cooldown timer.

        Opening blocks future calls for the cooldown window so repeated Ollama
        failures do not keep slowing or crashing the pipeline.
        """
        self.opened_at = self.now()
        self.half_open_in_flight = False
        self.transition_to(OPEN, reason)

    def allow_call(self) -> bool:
        """
        Decide whether the wrapped Ollama call may run right now.

        Closed circuits always allow calls, open circuits block until cooldown,
        and half-open circuits allow only one test call at a time.
        """
        if self.state == CLOSED:
            return True

        if self.state == OPEN:
            elapsed = self.now() - (self.opened_at or 0)
            if elapsed < self.cooldown_seconds:
                return False
            self.transition_to(
                HALF_OPEN,
                f"cooldown elapsed after {elapsed:.2f}s; allowing one test call",
            )

        if self.state == HALF_OPEN:
            if self.half_open_in_flight:
                return False
            self.half_open_in_flight = True
            return True

        return False

    def record_success(self) -> None:
        """
        Record a successful Ollama call and close the circuit if needed.

        Success resets the consecutive failure count; a successful half-open
        test proves the local model is healthy enough to resume normal calls.
        """
        if self.state == HALF_OPEN:
            self.consecutive_failures = 0
            self.opened_at = None
            self.half_open_in_flight = False
            self.transition_to(CLOSED, "half-open test call succeeded")
            return

        self.consecutive_failures = 0

    def record_failure(self, error: Exception) -> None:
        """
        Record a failed Ollama call and open the circuit when needed.

        Closed circuits trip after the configured failure threshold, while a
        failed half-open test immediately reopens for another cooldown period.
        """
        self.half_open_in_flight = False

        if self.state == HALF_OPEN:
            self.consecutive_failures = self.failure_threshold
            self.open_circuit(f"half-open test call failed: {error}")
            return

        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.open_circuit(
                f"{self.consecutive_failures} consecutive failures; latest: {error}"
            )

    def call(
        self,
        operation: Callable[[], T],
        fallback: Callable[[str], T],
    ) -> T:
        """
        Run an Ollama operation if the circuit allows it.

        The method returns the caller's degraded fallback whenever the circuit
        is open or the local operation fails, keeping the pipeline alive.
        """
        if not self.allow_call():
            return fallback(
                f"{self.name} circuit is open after repeated local Ollama failures"
            )

        try:
            result = operation()
        except Exception as error:
            self.record_failure(error)
            return fallback(str(error))

        self.record_success()
        return result


CHAT_CIRCUIT = CircuitBreaker("chat")
EMBEDDING_CIRCUIT = CircuitBreaker("embedding")


DEGRADED_RESPONSE_MARKER = "local model temporarily unavailable after repeated failures"


def build_degraded_chat_response(agent_name: str, company_name: str, reason: str) -> str:
    """
    Build a clear partial-output message for an unavailable local chat model.

    The system has no cloud fallback tier, so the safest degradation is an
    explicit local-only incomplete response that downstream agents can still use.
    """
    return (
        f"{agent_name} incomplete for {company_name}: {DEGRADED_RESPONSE_MARKER}. "
        f"Reason: {reason}. "
        "The pipeline is continuing with partial local output only."
    )


def is_degraded_chat_response(output: str) -> bool:
    """
    Detect whether an agent's text output is actually a circuit-breaker fallback.

    The Phase 13 trace logger needs to record status "degraded" instead of
    "success" for these responses, without duplicating the fallback wording
    used above, so it checks for this shared marker instead.
    """
    return DEGRADED_RESPONSE_MARKER in output


def run_chat_with_circuit(
    operation: Callable[[], str],
    agent_name: str,
    company_name: str,
) -> str:
    """
    Execute a local Ollama chat call through the shared chat circuit.

    All agent LLM calls use this wrapper so chat failures are counted together
    and degrade to a readable response instead of crashing the pipeline.
    """
    def degraded_chat_fallback(reason: str) -> str:
        """
        Convert a chat circuit failure into a partial agent response.

        The fallback keeps the function return type as text so downstream
        pipeline steps can continue with an explicit local-model warning.
        """
        return build_degraded_chat_response(agent_name, company_name, reason)

    return CHAT_CIRCUIT.call(
        operation=operation,
        fallback=degraded_chat_fallback,
    )


def run_embedding_with_circuit(operation: Callable[[], list[float]]) -> Optional[list[float]]:
    """
    Execute a local Ollama embedding call through the embedding circuit.

    Embedding failures degrade to None so Chroma lookup or storage can be skipped
    while the rest of the EDGAR and agent pipeline continues locally.
    """
    def degraded_embedding_fallback(reason: str) -> None:
        """
        Convert an embedding circuit failure into a skipped vector operation.

        Returning None tells vector_store.py to bypass Chroma work and continue
        without pretending a real embedding was created.
        """
        print(f"[CIRCUIT BREAKER] embedding degraded: {reason}")
        return None

    return EMBEDDING_CIRCUIT.call(
        operation=operation,
        fallback=degraded_embedding_fallback,
    )


def reset_circuit_breakers() -> None:
    """
    Reset module-level circuit breakers to their initial closed state.

    This gives tests a clean slate without changing production behavior, where
    the process-level breakers intentionally keep their state in memory.
    """
    global CHAT_CIRCUIT, EMBEDDING_CIRCUIT

    CHAT_CIRCUIT = CircuitBreaker("chat")
    EMBEDDING_CIRCUIT = CircuitBreaker("embedding")
