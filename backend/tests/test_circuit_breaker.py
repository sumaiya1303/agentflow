from utils.circuit_breaker import CLOSED, HALF_OPEN, OPEN, CircuitBreaker


class FakeClock:
    """
    Provide controllable time for circuit breaker tests.

    A fake clock lets tests verify the 30-second cooldown instantly instead of
    sleeping and making the test suite slow or flaky.
    """

    def __init__(self) -> None:
        """
        Start the fake clock at zero seconds.

        Beginning at a known value makes assertions about opened_at and elapsed
        cooldown behavior simple to understand.
        """
        self.current_time = 0.0

    def now(self) -> float:
        """
        Return the fake current time.

        The circuit breaker calls this exactly like a real clock, but tests can
        move it forward whenever they need to simulate cooldown expiry.
        """
        return self.current_time

    def advance(self, seconds: float) -> None:
        """
        Move fake time forward by a chosen number of seconds.

        Advancing manually lets each test trigger open, blocked, and half-open
        states without relying on real wall-clock delays.
        """
        self.current_time += seconds


def failing_operation() -> str:
    """
    Simulate a local Ollama call that raises an error.

    Tests use this to drive consecutive failures without needing Ollama running.
    """
    raise RuntimeError("simulated local Ollama failure")


def successful_operation() -> str:
    """
    Simulate a successful local Ollama call.

    Tests use this named operation instead of an anonymous function so every
    function introduced for Phase 12 has an explanatory docstring.
    """
    return "ok"


def fallback(reason: str) -> str:
    """
    Return a visible degraded response for blocked or failed calls.

    The exact reason is included so tests can confirm the circuit returned a
    fallback instead of executing a real operation.
    """
    return f"degraded: {reason}"


def trip_breaker(breaker: CircuitBreaker) -> None:
    """
    Force a breaker into open state with three simulated failures.

    Several tests need an already-open circuit, so this helper keeps the setup
    aligned with the production failure threshold.
    """
    for _ in range(3):
        breaker.call(failing_operation, fallback)


def test_normal_operation_keeps_circuit_closed() -> None:
    """
    Verify successful calls do not trip the circuit.

    Normal local Ollama responses should reset failure counts and leave the
    circuit closed so the pipeline continues at full capability.
    """
    clock = FakeClock()
    breaker = CircuitBreaker("chat", clock=clock.now)

    for _ in range(3):
        assert breaker.call(successful_operation, fallback) == "ok"

    assert breaker.state == CLOSED
    assert breaker.consecutive_failures == 0


def test_trips_open_after_three_consecutive_failures(capsys) -> None:
    """
    Verify three consecutive failures open the circuit.

    The threshold protects the pipeline from repeated local Ollama failures and
    logs the closed-to-open transition for later tracing.
    """
    clock = FakeClock()
    breaker = CircuitBreaker("chat", clock=clock.now)

    trip_breaker(breaker)

    assert breaker.state == OPEN
    assert breaker.consecutive_failures == 3
    assert breaker.opened_at == 0.0
    assert "chat: closed -> open" in capsys.readouterr().out


def test_open_circuit_blocks_calls_during_cooldown() -> None:
    """
    Verify open circuits block calls before the cooldown expires.

    Blocking avoids repeatedly hitting a local Ollama capability that has
    already failed several times in a row.
    """
    clock = FakeClock()
    breaker = CircuitBreaker("embedding", clock=clock.now)
    trip_breaker(breaker)
    attempted_calls = 0

    def successful_operation() -> str:
        """
        Count whether a blocked call accidentally reaches the operation.

        The operation should not run while the circuit is open and cooling down.
        """
        nonlocal attempted_calls
        attempted_calls += 1
        return "ok"

    clock.advance(29.0)
    result = breaker.call(successful_operation, fallback)

    assert result.startswith("degraded:")
    assert attempted_calls == 0
    assert breaker.state == OPEN


def test_half_open_after_cooldown_allows_exactly_one_test_call() -> None:
    """
    Verify cooldown expiry moves the circuit to half-open for one test call.

    The half-open state should permit the probe call while blocking any extra
    call attempt until that probe succeeds or fails.
    """
    clock = FakeClock()
    breaker = CircuitBreaker("chat", clock=clock.now)
    trip_breaker(breaker)
    seen_states = []
    second_call_allowed = []

    def half_open_probe() -> str:
        """
        Observe half-open state and simulate a second overlapping call attempt.

        Calling allow_call inside the probe verifies the in-flight guard blocks
        another test call while the first one is still running.
        """
        seen_states.append(breaker.state)
        second_call_allowed.append(breaker.allow_call())
        return "ok"

    clock.advance(30.0)
    result = breaker.call(half_open_probe, fallback)

    assert result == "ok"
    assert seen_states == [HALF_OPEN]
    assert second_call_allowed == [False]


def test_successful_half_open_call_closes_circuit(capsys) -> None:
    """
    Verify a successful half-open probe closes the circuit.

    Once local Ollama responds successfully after cooldown, normal operation can
    resume and the failure count should be reset.
    """
    clock = FakeClock()
    breaker = CircuitBreaker("chat", clock=clock.now)
    trip_breaker(breaker)

    clock.advance(30.0)
    result = breaker.call(successful_operation, fallback)

    assert result == "ok"
    assert breaker.state == CLOSED
    assert breaker.consecutive_failures == 0
    output = capsys.readouterr().out
    assert "chat: open -> half-open" in output
    assert "chat: half-open -> closed" in output


def test_failed_half_open_call_reopens_circuit(capsys) -> None:
    """
    Verify a failed half-open probe reopens the circuit.

    A failed test call means local Ollama is still unhealthy, so the breaker
    starts another cooldown window instead of resuming normal calls.
    """
    clock = FakeClock()
    breaker = CircuitBreaker("embedding", clock=clock.now)
    trip_breaker(breaker)

    clock.advance(30.0)
    result = breaker.call(failing_operation, fallback)

    assert result.startswith("degraded:")
    assert breaker.state == OPEN
    assert breaker.opened_at == 30.0
    output = capsys.readouterr().out
    assert "embedding: open -> half-open" in output
    assert "embedding: half-open -> open" in output
