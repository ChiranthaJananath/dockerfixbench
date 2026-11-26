"""
Verifier tests.

The old check asked one question: did the first 80 characters of the last
RAW log line reappear within 30 seconds? A plain restart passes that
whether or not anything was repaired, and "tick=27" vs "tick=28" read as
different errors. Every failure case below is one the old check waved
through.

Docker is replaced by a scripted fake, and the clock by a fake clock, so
the whole window runs instantly and deterministically.

State convention for `FakeContainer`: `states[0]` is the state at the
START of the window (what the baseline RestartCount is read from, after
the fix command has already returned), and `states[i]` is what poll `i`
observes. A short list holds its last state for the remaining polls.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.schemas.episode import (
    ContainerMetrics,
    ContainerState,
    LogEpisode,
    normalize_text,
)

WINDOW_S = 9  # with a 3s poll interval: polls at t=0,3,6,9 -> 4 polls


def state(status: str = "running", restart_count: int = 0,
          health: str | None = None) -> dict:
    """One scripted docker-inspect result."""
    inner: dict = {"Running": status == "running"}
    if health is not None:
        inner["Health"] = {"Status": health}
    return {
        "status": status,
        "attrs": {"RestartCount": restart_count, "State": inner},
    }


class FakeContainer:
    def __init__(self, states: list[dict], log_lines=(), logs_raise=False):
        self._states = states
        self._i = 0
        self._log_lines = list(log_lines)
        self._logs_raise = logs_raise
        self.reload_count = 0
        self._apply()

    def _apply(self):
        s = self._states[min(self._i, len(self._states) - 1)]
        self.status = s["status"]
        self.attrs = s["attrs"]

    def reload(self):
        self.reload_count += 1
        self._i += 1
        self._apply()

    def logs(self, since=None, until=None):
        if self._logs_raise:
            raise RuntimeError("daemon closed the stream")
        return ("\n".join(self._log_lines)).encode("utf-8")


class FakeClock:
    """Makes the polling loop advance without real waiting."""

    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


@pytest.fixture
def verify(monkeypatch):
    """
    Returns a callable that runs verify_fix against a scripted container.
    """
    import app.services.verification.checks as checks
    from app.core.config import settings

    settings.VERIFIER_POLL_SECONDS = 3

    def run(container: FakeContainer, normalized_signature: str = "",
            window_s: int = WINDOW_S, missing: bool = False):
        clock = FakeClock()
        monkeypatch.setattr(checks, "time", clock)

        if missing:
            from docker.errors import NotFound

            def get(name):
                raise NotFound("no such container")
        else:
            def get(name):
                return container

        monkeypatch.setattr(
            checks, "_client",
            lambda: SimpleNamespace(containers=SimpleNamespace(get=get)),
        )
        return checks.verify_fix("test-api", normalized_signature, window_s)

    return run


def signature_for(line: str) -> str:
    """The normalised signature the pipeline would produce for one line."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    episode = LogEpisode(
        container_name="test-api", window_start=now, window_end=now,
        lines=[line], metrics=ContainerMetrics(),
        state=ContainerState(status="running", exit_code=1),
    )
    return episode.normalized_signature()


# ----------------------------------------------------------------------
# (a)-(f): the four conditions
# ----------------------------------------------------------------------


def test_a_container_crashes_again_during_the_window(verify):
    """
    Restarted, looked fine, then died mid-window. The old check read the
    log window once at the end and called an empty window a success.
    """
    container = FakeContainer(
        [state("running", 1), state("running", 1), state("exited", 1)],
        log_lines=["ERROR dial tcp 10.0.0.5:5432: connection refused"],
    )
    success, notes = verify(container, signature_for("boot"))

    assert success is False
    assert "did not stay running" in notes
    assert "exited" in notes
    assert container.reload_count == 2, "must stop as soon as it sees the crash"


def test_b_container_stopped_at_a_poll(verify):
    container = FakeContainer([state("running", 0), state("exited", 0)])
    success, notes = verify(container, signature_for("boot"))

    assert success is False
    assert "did not stay running" in notes


def test_c_restart_count_increases_during_the_window(verify):
    """
    A restart loop: running at every poll, but docker keeps restarting it.
    Status alone never reveals this, and the log window is always fresh,
    so the old check reported success indefinitely.
    """
    container = FakeContainer([
        state("running", 2),   # baseline
        state("running", 2),
        state("running", 2),
        state("running", 3),   # restarted underneath us
    ])
    success, notes = verify(container, signature_for("boot"))

    assert success is False
    assert "RestartCount rose 2 -> 3" in notes
    assert "restart-looping" in notes


def test_d_healthcheck_becomes_unhealthy(verify):
    container = FakeContainer([
        state("running", 0, health="healthy"),
        state("running", 0, health="healthy"),
        state("running", 0, health="unhealthy"),
    ])
    success, notes = verify(container, signature_for("boot"))

    assert success is False
    assert "unhealthy" in notes


def test_e_normalized_signature_reappears_with_a_different_number(verify):
    """
    The point of normalising. The error came back with a new tick and a
    new timestamp, which a raw-substring check reads as a different line
    and therefore as a successful fix.
    """
    signature = signature_for(
        "2026-01-02T03:04:05.123 ERROR dial tcp: connection refused tick=27"
    )
    container = FakeContainer(
        [state("running", 0)],
        log_lines=[
            "INFO  starting api server",
            "2026-03-04T05:06:07.890 ERROR dial tcp: connection refused tick=53",
        ],
    )
    success, notes = verify(container, signature)

    assert success is False
    assert "reappeared" in notes


def test_e2_raw_substring_check_would_have_missed_it():
    """
    Pins down why normalisation is required, rather than assuming it.
    """
    old_line = "ERROR connection refused tick=27"
    new_line = "ERROR connection refused tick=53"

    # what the old check compared
    assert new_line.lower()[:80] not in old_line.lower()
    # what verify_fix compares
    assert normalize_text(new_line) == normalize_text(old_line)


def test_f_running_healthy_and_quiet_for_the_whole_window(verify):
    container = FakeContainer(
        [state("running", 1, health="healthy")],
        log_lines=["INFO  starting api server", "INFO  listening on port 8080"],
    )
    success, notes = verify(container, signature_for("connection refused tick=27"))

    assert success is True, notes
    assert "4 poll(s)" in notes, notes
    assert container.reload_count == 4, "must poll across the whole window"


def test_f2_no_healthcheck_is_not_a_failure(verify):
    """An image without a healthcheck must not be penalised for it."""
    container = FakeContainer([state("running", 0)], log_lines=["INFO fine"])
    success, notes = verify(container, signature_for("connection refused"))

    assert success is True, notes


def test_starting_health_mid_window_is_not_a_failure(verify):
    """
    A just-restarted container reports "starting" for a while. That is
    only a failure if it never leaves.
    """
    container = FakeContainer([
        state("running", 0, health="starting"),
        state("running", 0, health="starting"),
        state("running", 0, health="healthy"),
    ], log_lines=["INFO fine"])

    success, notes = verify(container, signature_for("connection refused"))
    assert success is True, notes


def test_health_still_starting_at_the_final_poll_is_a_failure(verify):
    """
    A container stuck in "starting" for the whole window has not come
    back -- it is just not dead yet. Logs are clean and it never reports
    unhealthy, so every other condition passes; only the final-poll check
    catches it.
    """
    container = FakeContainer(
        [state("running", 0, health="starting")],
        log_lines=["INFO  still warming up"],
    )
    success, notes = verify(container, signature_for("connection refused"))

    assert success is False
    assert "never became healthy" in notes
    assert "starting" in notes


def test_healthy_at_the_final_poll_after_starting_is_a_success(verify):
    """The boundary case: it became healthy on the very last poll."""
    container = FakeContainer([
        state("running", 0, health="starting"),
        state("running", 0, health="starting"),
        state("running", 0, health="starting"),
        state("running", 0, health="starting"),
        state("running", 0, health="healthy"),
    ], log_lines=["INFO fine"])

    success, notes = verify(container, signature_for("connection refused"))
    assert success is True, notes
    assert "health=healthy" in notes


# ----------------------------------------------------------------------
# Unobservable is not success
# ----------------------------------------------------------------------


def test_missing_container_is_a_failure(verify):
    success, notes = verify(FakeContainer([state()]), "sig", missing=True)
    assert success is False
    assert "does not exist" in notes


def test_unreadable_logs_fail_closed(verify):
    """An unverifiable fix must not be written back as knowledge."""
    container = FakeContainer([state("running", 0)], logs_raise=True)
    success, notes = verify(container, signature_for("connection refused"))

    assert success is False
    assert "Could not read post-fix logs" in notes


def test_short_normalised_lines_do_not_false_match(verify):
    """
    After digits collapse to "#", a generic line must not be mistaken for
    the signature it happens to be a substring of.
    """
    container = FakeContainer(
        [state("running", 0)],
        log_lines=["tick 7", "ok", "#"],
    )
    success, notes = verify(
        container, signature_for("worker tick 7 failed to reach the database"),
    )
    assert success is True, notes


# ----------------------------------------------------------------------
# One implementation, two callers
# ----------------------------------------------------------------------


def test_live_verifier_and_harness_call_the_same_verify_fix(monkeypatch):
    """
    The harness used to carry its own copy of the heuristic, so it
    measured the copy rather than the deployed system. A single patch on
    `checks.verify_fix` must now intercept both paths.
    """
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier_agent
    import eval.harness.run_eval as harness
    from app.core.config import settings

    calls: list[tuple] = []

    def spy(container_name, signature, window_s):
        calls.append((container_name, signature, window_s))
        return True, "intercepted"

    monkeypatch.setattr(checks, "verify_fix", spy)

    # live path
    settings.VERIFIER_WAIT_SECONDS = 7
    monkeypatch.setattr(verifier_agent, "SessionLocal", _null_session_factory())
    monkeypatch.setattr(verifier_agent, "_write_back_to_rag", lambda *a: None)
    verifier_agent._verify_and_writeback(
        container_name="live-c", category="network",
        error_signature="exit=1|connection refused tick=27",
        normalized_signature="exit=#|connection refused tick=#",
        executed_command="restart", confidence=0.9,
    )

    # harness path
    harness.run_system_verifier("eval-c", "exit=1|connection refused tick=27", 5)

    assert len(calls) == 2, calls
    # Both paths hand it the RAW signature: the check matches only the
    # fault-announcing lines, and normalisation collapses the newlines
    # that tell them apart.
    assert calls[0] == ("live-c", "exit=1|connection refused tick=27", 7)
    assert calls[1] == ("eval-c", "exit=1|connection refused tick=27", 5)
    assert calls[0][1] == calls[1][1], "both must match on the same signature"


def test_harness_no_longer_has_its_own_heuristic():
    """The duplicated implementation is gone, not merely unused."""
    import inspect

    import eval.harness.run_eval as harness

    source = inspect.getsource(harness.run_system_verifier)
    assert "checks.verify_fix" in source
    assert "[:80]" not in source, "the old 80-character heuristic is still here"


# ----------------------------------------------------------------------
# (g) write-back only after N verified successes
# ----------------------------------------------------------------------


def _null_session_factory():
    class NullSession:
        def add(self, obj):
            pass

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

        def query(self, *a, **kw):
            return self

        def filter(self, *a, **kw):
            return self

        def all(self):
            return []

    return lambda: NullSession()


@pytest.fixture
def sqlite_sessions():
    """
    Real SQLAlchemy sessions over in-memory SQLite.

    FixOutcome uses only portable column types, so the success count is
    exercised as a genuine query rather than against a hand-rolled fake
    that could agree with a wrong implementation.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.models.fix_outcome import FixOutcome

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    FixOutcome.__table__.create(engine)
    return sessionmaker(bind=engine)


RAW_FIRST = "exit=1|dial tcp: connection refused tick=27"
RAW_SECOND = "exit=1|dial tcp: connection refused tick=41"
NORMALISED = normalize_text(RAW_FIRST)


def test_g_writeback_waits_for_two_verified_successes(sqlite_sessions, monkeypatch):
    """
    One success is not evidence: the check can pass for a fix that merely
    restarted the container. The second success is what promotes it to
    knowledge.
    """
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier_agent
    from app.core.config import settings
    from app.models.fix_outcome import FixOutcome

    settings.VERIFIER_MIN_SUCCESSES = 2
    settings.ENABLE_VERIFIER_WRITEBACK = True
    settings.VERIFIER_WAIT_SECONDS = 0

    writes: list[tuple] = []
    monkeypatch.setattr(checks, "verify_fix", lambda *a, **kw: (True, "held"))
    monkeypatch.setattr(verifier_agent, "SessionLocal", sqlite_sessions)
    monkeypatch.setattr(verifier_agent, "_write_back_to_rag",
                        lambda *a: writes.append(a))

    base = dict(container_name="test-api", category="network",
                executed_command="restart", confidence=0.9,
                normalized_signature=NORMALISED)

    # Note the different raw signatures: the count must key on the
    # normalised form, so these two are the SAME remediation.
    assert RAW_FIRST != RAW_SECOND
    assert normalize_text(RAW_FIRST) == normalize_text(RAW_SECOND) == NORMALISED

    verifier_agent._verify_and_writeback(error_signature=RAW_FIRST, **base)
    assert writes == [], "the first success must not be written back"

    verifier_agent._verify_and_writeback(error_signature=RAW_SECOND, **base)
    assert len(writes) == 1, "the second success must be written back"

    # The audit trail keeps the raw text both times.
    db = sqlite_sessions()
    try:
        rows = db.query(FixOutcome).order_by(FixOutcome.id).all()
        assert [r.error_signature for r in rows] == [RAW_FIRST, RAW_SECOND]
        assert all(r.success for r in rows)
    finally:
        db.close()


def test_g2_failures_do_not_count_towards_the_threshold(sqlite_sessions, monkeypatch):
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier_agent
    from app.core.config import settings

    settings.VERIFIER_MIN_SUCCESSES = 2
    settings.ENABLE_VERIFIER_WRITEBACK = True
    settings.VERIFIER_WAIT_SECONDS = 0

    writes: list[tuple] = []
    monkeypatch.setattr(verifier_agent, "SessionLocal", sqlite_sessions)
    monkeypatch.setattr(verifier_agent, "_write_back_to_rag",
                        lambda *a: writes.append(a))

    base = dict(container_name="test-api", category="network",
                executed_command="restart", confidence=0.9,
                normalized_signature=NORMALISED, error_signature=RAW_FIRST)

    monkeypatch.setattr(checks, "verify_fix", lambda *a, **kw: (False, "crashed"))
    verifier_agent._verify_and_writeback(**base)
    verifier_agent._verify_and_writeback(**base)
    assert writes == [], "failed verifications must never write back"

    monkeypatch.setattr(checks, "verify_fix", lambda *a, **kw: (True, "held"))
    verifier_agent._verify_and_writeback(**base)
    assert writes == [], "one success after two failures is still only one"
    verifier_agent._verify_and_writeback(**base)
    assert len(writes) == 1


def test_g4_a_failure_resets_the_success_run(sqlite_sessions, monkeypatch):
    """
    success, success, failure, success -> 1, and no write-back.

    A command that works intermittently is not knowledge. Counting
    lifetime totals would let it accumulate past the threshold however
    often it also fails.
    """
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier_agent
    from app.core.config import settings

    settings.VERIFIER_MIN_SUCCESSES = 2
    settings.ENABLE_VERIFIER_WRITEBACK = True
    settings.VERIFIER_WAIT_SECONDS = 0

    writes: list[tuple] = []
    monkeypatch.setattr(verifier_agent, "SessionLocal", sqlite_sessions)
    monkeypatch.setattr(verifier_agent, "_write_back_to_rag",
                        lambda *a: writes.append(a))

    base = dict(container_name="test-api", category="network",
                executed_command="restart", confidence=0.9,
                normalized_signature=NORMALISED, error_signature=RAW_FIRST)

    def verdict(ok):
        monkeypatch.setattr(
            checks, "verify_fix",
            lambda *a, **kw: (ok, "held" if ok else "crashed"),
        )

    # success, success -> threshold reached, written back once
    verdict(True)
    verifier_agent._verify_and_writeback(**base)
    verifier_agent._verify_and_writeback(**base)
    assert len(writes) == 1, "two consecutive successes should write back"

    # failure -> the run is broken
    verdict(False)
    verifier_agent._verify_and_writeback(**base)

    # success -> this is run length 1, not 3
    verdict(True)
    verifier_agent._verify_and_writeback(**base)

    db = sqlite_sessions()
    try:
        streak = verifier_agent.count_consecutive_successes(
            db, "network", NORMALISED, "restart")
    finally:
        db.close()

    assert streak == 1, f"expected the run to restart at 1, got {streak}"
    assert len(writes) == 1, "the post-failure success must not write back again"


def test_g5_consecutive_count_ignores_other_remediations(sqlite_sessions):
    """
    A failure of a DIFFERENT command or category must not reset this
    remediation's run, and must not extend it either.
    """
    from app.models.fix_outcome import FixOutcome
    from app.services.verification.verifier_agent import (
        count_consecutive_successes,
    )

    db = sqlite_sessions()
    try:
        for category, command, sig, ok in [
            ("network", "restart", RAW_FIRST, True),
            ("network", "prune", RAW_FIRST, False),       # other command
            ("disk", "restart", RAW_FIRST, False),        # other category
            ("network", "restart", "exit=1|out of memory", False),  # other error
            ("network", "restart", RAW_SECOND, True),
        ]:
            db.add(FixOutcome(
                container_name="c", category=category, error_signature=sig,
                executed_command=command, confidence=0.9, success=ok, notes="",
            ))
        db.commit()

        assert count_consecutive_successes(db, "network", NORMALISED, "restart") == 2
    finally:
        db.close()


def test_g3_success_count_keys_on_category_and_command(sqlite_sessions):
    """
    A success for a different command, category or error must not count
    towards this remediation's threshold.
    """
    from app.models.fix_outcome import FixOutcome
    from app.services.verification.verifier_agent import (
        count_consecutive_successes as count_successes,
    )

    db = sqlite_sessions()
    try:
        # Order matters now that the count is a run: the early failure is
        # what the run starts after, and nothing below it may leak across
        # a category, command or error boundary.
        for category, command, sig, ok in [
            ("network", "restart", RAW_FIRST, False),   # resets, then:
            ("network", "restart", RAW_FIRST, True),    # counts
            ("network", "restart", RAW_SECOND, True),   # counts (same normalised)
            ("network", "prune", RAW_FIRST, True),      # other command
            ("disk", "restart", RAW_FIRST, True),       # other category
            ("network", "restart", "exit=1|out of memory", True),  # other error
        ]:
            db.add(FixOutcome(
                container_name="c", category=category, error_signature=sig,
                executed_command=command, confidence=0.9, success=ok, notes="",
            ))
        db.commit()

        assert count_successes(db, "network", NORMALISED, "restart") == 2
        assert count_successes(db, "network", NORMALISED, "prune") == 1
        assert count_successes(db, "disk", NORMALISED, "restart") == 1
        assert count_successes(db, "network", "exit=#|out of memory", "restart") == 1
        assert count_successes(db, "network", NORMALISED, "nonexistent") == 0
    finally:
        db.close()


def test_min_successes_of_one_writes_back_immediately(sqlite_sessions, monkeypatch):
    """The threshold is configurable, not hard-coded at two."""
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier_agent
    from app.core.config import settings

    settings.VERIFIER_MIN_SUCCESSES = 1
    settings.ENABLE_VERIFIER_WRITEBACK = True

    writes: list[tuple] = []
    monkeypatch.setattr(checks, "verify_fix", lambda *a, **kw: (True, "held"))
    monkeypatch.setattr(verifier_agent, "SessionLocal", sqlite_sessions)
    monkeypatch.setattr(verifier_agent, "_write_back_to_rag",
                        lambda *a: writes.append(a))

    verifier_agent._verify_and_writeback(
        container_name="test-api", category="network",
        error_signature=RAW_FIRST, normalized_signature=NORMALISED,
        executed_command="restart", confidence=0.9,
    )
    assert len(writes) == 1


# ----------------------------------------------------------------------
# The normalised signature reaches the verifier from both entry points
# ----------------------------------------------------------------------


@pytest.fixture
def stub_docker_env(monkeypatch):
    """
    Let modules that build a Docker client at import time be imported
    without a running daemon. `watcher` and `allow_list` both do
    `docker.from_env()` at module scope; `checks` deliberately does not.
    """
    import docker

    monkeypatch.setattr(docker, "from_env", lambda *a, **kw: SimpleNamespace())
    yield


def test_watcher_and_actions_pass_the_normalised_signature(stub_docker_env):
    """
    Requirement 3: both entry points hand the verifier the normalised
    signature, while the raw one stays on the FixOutcome audit row.
    """
    import inspect

    import app.api.v1.actions as actions_api
    import app.services.orchestrator.watcher as watcher

    for module in (watcher, actions_api):
        source = inspect.getsource(module)
        assert "normalized_signature=" in source, module.__name__
        # the raw signature is still what the audit row gets
        assert "error_signature=" in source, module.__name__

    from app.services.execution.action_manager import PendingAction

    assert "normalized_signature" in PendingAction.__dataclass_fields__
    assert "error_signature" in PendingAction.__dataclass_fields__


def test_schedule_verification_requires_the_normalised_signature(stub_docker_env):
    """
    A caller that forgets it should fail loudly rather than verify
    against an empty signature, which would always look like success.
    """
    import inspect

    from app.services.verification.verifier_agent import schedule_verification

    params = inspect.signature(schedule_verification).parameters
    assert "normalized_signature" in params
    assert params["normalized_signature"].default is inspect.Parameter.empty


def test_pending_action_keeps_both_signatures(stub_docker_env):
    from app.services.execution import action_manager

    action = action_manager.create(
        container_name="c", category="network", command="restart",
        confidence=0.9, source="rag", reason="r",
        error_signature=RAW_FIRST, normalized_signature=NORMALISED,
    )
    assert action.error_signature == RAW_FIRST
    assert action.normalized_signature == NORMALISED


# ----------------------------------------------------------------------
# Only the ERROR lines of a signature count as recurrence
#
# The signature is the episode's last three log lines, so it routinely
# contains benign ones. Matching the whole signature failed a fix exactly
# when it worked: the container restarted, so of course it printed its
# boot line again.
# ----------------------------------------------------------------------


def raw_signature_for(lines: list[str]) -> str:
    """The RAW multi-line signature the pipeline would produce."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    episode = LogEpisode(
        container_name="test-api", window_start=now, window_end=now,
        lines=lines, metrics=ContainerMetrics(),
        state=ContainerState(status="running", exit_code=1),
    )
    return episode.signature()


def test_a_benign_line_reappearing_after_a_real_fix_is_a_success(verify):
    """
    The required case: the fix worked -- the error is gone -- but the
    restarted container printed the same harmless boot line that sat above
    the error in the signature. That is not a recurrence.
    """
    signature = raw_signature_for([
        "INFO starting api server",
        "2026-01-02T03:04:05.123 ERROR dial tcp: connection refused tick=27",
    ])
    assert "INFO starting api server" in signature

    container = FakeContainer(
        [state("running", 0)],
        log_lines=[
            "INFO starting api server",          # the benign line, verbatim
            "INFO connected to 10.0.0.5:5432, pool ready",
        ],
    )
    success, notes = verify(container, signature)

    assert success is True, notes
    assert "absent" in notes


def test_the_error_line_of_the_same_signature_still_fails(verify):
    """
    The other half: the benign line is ignored, the error line is not.
    Same signature, same window, one different log line.
    """
    signature = raw_signature_for([
        "INFO starting api server",
        "2026-01-02T03:04:05.123 ERROR dial tcp: connection refused tick=27",
    ])
    container = FakeContainer(
        [state("running", 0)],
        log_lines=[
            "INFO starting api server",
            "2026-03-04T05:06:07.890 ERROR dial tcp: connection refused tick=53",
        ],
    )
    success, notes = verify(container, signature)

    assert success is False
    assert "reappeared" in notes


def test_error_lines_are_recognised_by_level_or_by_keyword():
    from app.services.verification.checks import ERROR_KEYWORDS, is_error_line

    # by level
    assert is_error_line("2026-01-02 ERROR something broke")
    assert is_error_line("FATAL: cannot continue")
    assert is_error_line("CRITICAL unrecoverable state")
    assert is_error_line("level=error msg=boom")
    # by keyword, with no level marker at all
    assert is_error_line("dial tcp 10.0.0.5:5432: connection refused")
    assert is_error_line("write failed: no space left on device")
    # neither
    assert not is_error_line("INFO starting api server")
    assert not is_error_line("WARN cache miss for key user:42")
    assert not is_error_line("")
    # the keyword list is the one the write-back shares
    import app.services.verification.verifier_agent as verifier_agent

    assert verifier_agent.ERROR_KEYWORDS is ERROR_KEYWORDS


def test_the_needles_are_the_error_lines_with_the_exit_prefix_stripped():
    from app.services.verification.checks import signature_needles

    signature = (
        "exit=137|INFO starting api server\n"
        "2026-01-02T03:04:05.123 ERROR dial tcp: connection refused tick=27"
    )
    needles = signature_needles(signature)

    assert needles == ["#ts error dial tcp: connection refused tick=#"]
    # "exit=#|" never appears in a container's logs, so a needle carrying
    # it could never match
    assert not any("exit=" in n for n in needles)


def test_a_signature_with_no_error_line_falls_back_to_the_last_line():
    """
    An episode identified only by its exit code still has to be checked
    for recurrence, so something must stand in. The last line is the one
    the episode was cut at.
    """
    from app.services.verification.checks import signature_needles

    signature = ("exit=1|INFO worker starting up\n"
                 "INFO shutting down after processing 41 jobs")
    needles = signature_needles(signature)

    assert needles == ["info shutting down after processing # jobs"]


def test_a_normalised_signature_is_still_accepted():
    """
    Back-compatibility: a caller with only the normalised form passes one
    collapsed line, which is treated as one line. Callers that have the
    raw signature should pass it -- that is the whole point -- but this
    path must not silently stop matching.
    """
    from app.schemas.episode import normalize_text
    from app.services.verification.checks import signature_needles

    normalised = normalize_text(
        "exit=1|2026-01-02T03:04:05.123 ERROR connection refused tick=27")
    assert signature_needles(normalised) == [
        "#ts error connection refused tick=#"]


def test_a_needle_shorter_than_the_floor_is_dropped():
    """
    After digits collapse to "#", a short line matches almost anything.
    """
    from app.services.verification.checks import signature_needles

    assert signature_needles("exit=1|ERROR 42") == []


# ----------------------------------------------------------------------
# The consecutive-success streak is keyed on the CANONICAL command
#
# The raw command embeds the container name, and the container name is not
# part of the remediation. Keying on it meant the streak could never
# exceed 1 in any run that creates a container per episode -- which is
# every evaluation run -- so VERIFIER_MIN_SUCCESSES silently never fired.
# Observed for real: 8 FixOutcome rows, 8 distinct raw commands, 2
# distinct remediations, streak stuck at 1.
# ----------------------------------------------------------------------


def _outcome_db():
    """A real SQLite session with the FixOutcome table only."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.models.fix_outcome import FixOutcome

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    FixOutcome.__table__.create(engine)
    return sessionmaker(bind=engine)()


def _record(db, *, category, container, command_for, signature, success):
    from app.models.fix_outcome import FixOutcome

    db.add(FixOutcome(
        container_name=container,
        category=category,
        error_signature=signature,
        executed_command=command_for(container),
        confidence=0.9,
        success=success,
        notes="",
    ))
    db.commit()


def restart_of(container: str) -> str:
    return f'client.containers.get("{container}").restart()'


def kill_of(container: str) -> str:
    return f'client.containers.get("{container}").kill(signal="SIGKILL")'


SIG = "exit=137|ERROR allocating oversized import buffer"


def test_a_streak_builds_across_different_container_names():
    """
    The case that was broken. Two rounds of the same scenario produce two
    different container names, and the gate has to see one remediation
    that worked twice -- not two unrelated ones that each worked once.
    """
    from app.schemas.episode import normalize_text
    from app.services.verification.verifier_agent import count_consecutive_successes

    db = _outcome_db()
    normalised = normalize_text(SIG)
    try:
        _record(db, category="oom", container="dfb-oom-001-aaaa1111",
                command_for=restart_of, signature=SIG, success=True)
        assert count_consecutive_successes(
            db, "oom", normalised, restart_of("dfb-oom-001-bbbb2222")) == 1

        _record(db, category="oom", container="dfb-oom-001-bbbb2222",
                command_for=restart_of, signature=SIG, success=True)
        # two rounds, two container names, one remediation -> streak of 2
        assert count_consecutive_successes(
            db, "oom", normalised, restart_of("dfb-oom-001-cccc3333")) == 2
    finally:
        db.close()


def test_a_different_remediation_does_not_contribute_to_the_streak():
    """
    Canonicalising the container name must not blur two different
    commands together.
    """
    from app.schemas.episode import normalize_text
    from app.services.verification.verifier_agent import count_consecutive_successes

    db = _outcome_db()
    normalised = normalize_text(SIG)
    try:
        _record(db, category="oom", container="dfb-oom-001-aaaa1111",
                command_for=restart_of, signature=SIG, success=True)
        _record(db, category="oom", container="dfb-oom-001-bbbb2222",
                command_for=kill_of, signature=SIG, success=True)

        assert count_consecutive_successes(
            db, "oom", normalised, restart_of("x")) == 1
        assert count_consecutive_successes(
            db, "oom", normalised, kill_of("x")) == 1
    finally:
        db.close()


def test_a_failure_still_resets_a_streak_built_across_names():
    from app.schemas.episode import normalize_text
    from app.services.verification.verifier_agent import count_consecutive_successes

    db = _outcome_db()
    normalised = normalize_text(SIG)
    try:
        for i, ok in enumerate([True, True, False, True]):
            _record(db, category="oom", container=f"dfb-oom-001-{i:04d}",
                    command_for=restart_of, signature=SIG, success=ok)
        assert count_consecutive_successes(
            db, "oom", normalised, restart_of("fresh")) == 1
    finally:
        db.close()


def test_a_different_category_or_signature_is_a_different_key():
    from app.schemas.episode import normalize_text
    from app.services.verification.verifier_agent import count_consecutive_successes

    db = _outcome_db()
    try:
        _record(db, category="oom", container="dfb-a",
                command_for=restart_of, signature=SIG, success=True)
        _record(db, category="network", container="dfb-b",
                command_for=restart_of, signature=SIG, success=True)

        assert count_consecutive_successes(
            db, "oom", normalize_text(SIG), restart_of("x")) == 1
        assert count_consecutive_successes(
            db, "oom", normalize_text("exit=1|something else entirely"),
            restart_of("x")) == 0
    finally:
        db.close()


def test_the_streak_key_matches_the_dedup_key():
    """
    The gate and the document it writes must agree on what "the same
    remediation" means, or a fix could be confirmed twice and still be
    stored as two documents.
    """
    from app.services.verification.verifier_agent import (canonical_command,
                                                          verifier_doc_meta)

    first = restart_of("dfb-oom-001-aaaa1111")
    second = restart_of("dfb-oom-001-bbbb2222")

    assert canonical_command(first) == canonical_command(second)
    assert verifier_doc_meta("oom", "sig", first) == \
        verifier_doc_meta("oom", "sig", second)


# ----------------------------------------------------------------------
# The post-fix window must not include the fix's own fault
#
# Found in a real run: `unhealthy_hang_002` under C4_calibrated reported
# "Error signature reappeared in the post-fix window: 'error: task queue
# stalled, worker unresponsive'" while the independent oracle said the
# container was running and healthy at the end of its window. The same fix
# passed under four other configurations -- it was a coin flip, not a
# property of the fix.
#
# Cause: docker-py converts a `since` datetime to an INTEGER Unix timestamp
# and discards the microseconds, so `since=12:00:00.9` is sent as
# `12:00:00` and the daemon returns the whole of that second -- including up
# to a second of log from before the fix ran. A restart does not clear a
# container's log history, so those lines are the fault itself.
# ----------------------------------------------------------------------


class TimestampedContainer:
    """
    A container whose `logs(since=...)` behaves like the daemon's: `since` is
    truncated to a whole second, and everything from that second onwards is
    returned. Log history survives a restart, because it does.
    """

    def __init__(self, lines, states=None):
        #: (emitted_at, text) -- emitted_at as a float Unix timestamp.
        self._lines = list(lines)
        self._states = states or [state("running", 0)]
        self._i = 0
        self.reload_count = 0
        self._apply()

    def _apply(self):
        s = self._states[min(self._i, len(self._states) - 1)]
        self.status = s["status"]
        self.attrs = s["attrs"]

    def reload(self):
        self.reload_count += 1
        self._i += 1
        self._apply()

    def logs(self, since=None, until=None, tail=None):
        import docker.utils

        if since is None:
            kept = [text for _, text in self._lines]
        else:
            # The daemon sees whole seconds only.
            cutoff = docker.utils.datetime_to_timestamp(since)
            kept = [text for at, text in self._lines if at >= cutoff]
        return ("\n".join(kept)).encode("utf-8")


def test_the_window_start_is_rounded_up_to_the_next_second():
    from datetime import datetime, timezone

    import docker.utils

    from app.services.verification.checks import post_fix_window_start

    fix_finished = datetime(2026, 10, 10, 18, 0, 28, 903591,
                            tzinfo=timezone.utc)
    rounded = post_fix_window_start(fix_finished)

    assert rounded.microsecond == 0
    assert rounded > fix_finished
    # and the daemon now receives a second that starts AFTER the fix
    assert (docker.utils.datetime_to_timestamp(rounded)
            > docker.utils.datetime_to_timestamp(fix_finished))


def test_a_whole_second_is_left_alone():
    from datetime import datetime, timezone

    from app.services.verification.checks import post_fix_window_start

    exact = datetime(2026, 10, 10, 18, 0, 28, tzinfo=timezone.utc)

    assert post_fix_window_start(exact) == exact


def test_a_fault_logged_just_before_the_fix_is_not_a_recurrence(verify,
                                                               monkeypatch):
    """
    The real failure, reproduced. The container logged its error 0.4s before
    the fix finished and only INFO lines afterwards -- which is a repaired
    container, and used to be reported as the error coming back.
    """
    from datetime import datetime, timezone

    import app.services.verification.checks as checks

    fix_finished = datetime(2026, 10, 10, 18, 0, 28, 903591,
                            tzinfo=timezone.utc)
    second = int(fix_finished.timestamp())
    monkeypatch.setattr(checks, "datetime",
                        _FrozenDatetime(fix_finished))

    container = TimestampedContainer([
        # pre-fix: the fault, in the SAME whole second as the fix finishing
        (second + 0.5, "ERROR: task queue stalled, worker unresponsive"),
        # post-fix: the recovered container
        (second + 1.2, "INFO worker recovered, queue draining"),
        (second + 3.2, "INFO queue depth 0"),
    ])

    success, notes = verify(
        container,
        signature_for("ERROR: task queue stalled, worker unresponsive"))

    assert success is True, notes
    assert "reappeared" not in notes


def test_a_fault_that_really_does_come_back_is_still_caught(verify,
                                                            monkeypatch):
    """
    The other direction: rounding up must not blind the check to a fault that
    keeps firing.
    """
    from datetime import datetime, timezone

    import app.services.verification.checks as checks

    fix_finished = datetime(2026, 10, 10, 18, 0, 28, 903591,
                            tzinfo=timezone.utc)
    second = int(fix_finished.timestamp())
    monkeypatch.setattr(checks, "datetime", _FrozenDatetime(fix_finished))

    container = TimestampedContainer([
        (second + 0.5, "ERROR: task queue stalled, worker unresponsive"),
        (second + 2.5, "ERROR: task queue stalled, worker unresponsive"),
        (second + 4.5, "ERROR: task queue stalled, worker unresponsive"),
    ])

    success, notes = verify(
        container,
        signature_for("ERROR: task queue stalled, worker unresponsive"))

    assert success is False
    assert "reappeared" in notes


def test_the_oracle_keeps_its_own_copy_of_this_rule():
    """
    Both sides round up, and each does it in its own code: the oracle may not
    import from the module it judges, so the duplication is deliberate. This
    is why the oracle got `unhealthy_hang_002` right while the verifier did
    not -- the oracle had already been fixed.
    """
    import inspect

    import eval.harness.run_eval as harness

    from app.services.verification import checks

    assert "timedelta(seconds=1)" in inspect.getsource(harness._rfc3339)
    assert "timedelta(seconds=1)" in inspect.getsource(
        checks.post_fix_window_start)
    # and the oracle still imports nothing from the verifier
    assert "verification" not in inspect.getsource(harness._rfc3339)


class _FrozenDatetime:
    """`datetime` with `now()` pinned, so the window is deterministic."""

    def __init__(self, moment):
        self._moment = moment

    def now(self, tz=None):
        return self._moment

    def __getattr__(self, name):
        from datetime import datetime as real

        return getattr(real, name)


# ----------------------------------------------------------------------
# The verifier's reason reaches the record on EVERY path
#
# A bare False says the verifier rejected the fix but not which of its four
# checks rejected it -- a container that died, a restart loop, a healthcheck
# that never went green, and the error signature coming back are four
# different findings. The notes used to be printed to stderr and dropped on
# the non-write-back path, so a disagreement with the oracle could only be
# diagnosed from the console log of the run that produced it. One such
# disagreement was a sub-second log-window leak, and finding it needed the
# note.
# ----------------------------------------------------------------------


def test_the_harness_verifier_returns_its_reason_not_just_a_verdict(monkeypatch):
    import app.services.verification.checks as checks
    import eval.harness.run_eval as harness

    monkeypatch.setattr(checks, "verify_fix",
                        lambda *a, **kw: (False, "RestartCount rose 2 -> 3"))

    success, notes = harness.run_system_verifier("c", "exit=1|boom", 5)

    assert success is False
    assert notes == "RestartCount rose 2 -> 3"


def test_the_reason_is_stored_without_write_back(monkeypatch):
    """
    The path a plain ablation run takes. It is the one that used to drop the
    note.
    """
    import app.services.verification.checks as checks
    import eval.harness.run_eval as harness

    monkeypatch.setattr(
        checks, "verify_fix",
        lambda *a, **kw: (False, "Healthcheck still 'starting' at the end of "
                                 "the 30s window"))

    rec = _run_one_scenario(monkeypatch, harness, writeback=False)

    assert rec.error is None, rec.error
    assert rec.verifier_success is False
    assert "starting" in rec.verifier_notes
    assert rec.oracle_notes, "and the oracle's reason is still there too"


def test_the_reason_is_stored_with_write_back(monkeypatch):
    """
    The write-back path already kept it; this pins that both paths agree.
    """
    import eval.harness.run_eval as harness

    def fake_writeback(rec, legacy):
        rec.verifier_success = True
        rec.verifier_notes = "Stayed running across 11 poll(s) over 30s"
        rec.written_doc_ids = []

    monkeypatch.setattr(harness, "run_verification_with_writeback",
                        fake_writeback)

    rec = _run_one_scenario(monkeypatch, harness, writeback=True)

    assert rec.verifier_success is True
    assert "Stayed running" in rec.verifier_notes


def test_a_verifier_that_raises_records_why(monkeypatch):
    import app.services.verification.checks as checks
    import eval.harness.run_eval as harness

    def boom(*a, **kw):
        raise RuntimeError("daemon went away")

    monkeypatch.setattr(checks, "verify_fix", boom)

    rec = _run_one_scenario(monkeypatch, harness, writeback=False)

    assert rec.verifier_success is None, "no verdict, rather than a false one"
    assert "RuntimeError: daemon went away" in rec.verifier_notes


def test_a_record_can_explain_a_disagreement_on_its_own():
    """
    What the plumbing is for: given a record where the two judges disagree, a
    reader can see which check decided without the console log of the run.
    """
    import eval.harness.run_eval as harness

    rec = harness.DecisionRecord(
        scenario_id="unhealthy_hang_002", fault_class="application",
        frequency_tier="high", remediable=True, config="C4_calibrated",
        run_index=0, container_name="c",
        verifier_success=False,
        verifier_notes="Error signature reappeared in the post-fix window: "
                       "'error: task queue stalled, worker unresponsive'",
        oracle_success=True,
        oracle_notes="stability: running, no restarts, for the whole 10s "
                     "window (6 poll(s)); healthy at the end of the window")

    from dataclasses import asdict

    row = asdict(rec)
    assert row["verifier_success"] != row["oracle_success"]
    assert "reappeared" in row["verifier_notes"]
    assert "healthy" in row["oracle_notes"]


def _run_one_scenario(monkeypatch, harness, writeback):
    """One real run_scenario with Docker, the pipeline and the oracle faked."""
    empty = {"containers": set(), "volumes": set(), "networks": set()}

    def fake_pipeline(container_name, rec, *, operator="always"):
        rec.executed = True
        rec.outcome = "executed"
        rec.proposed_command = f'client.containers.get("{container_name}").restart()'
        rec.error_signature = "exit=1|ERROR: task queue stalled"
        rec.error_signature_normalized = "exit=#|error: task queue stalled"

    monkeypatch.setattr(harness, "docker", lambda *a, **kw: (0, "", ""))
    monkeypatch.setattr(harness, "ensure_image", lambda image: None)
    monkeypatch.setattr(harness, "start_container", lambda *a, **kw: (0, "ok"))
    monkeypatch.setattr(harness, "snapshot_docker_state", lambda: dict(empty))
    monkeypatch.setattr(harness, "detect_side_effects", lambda *a: (False, ""))
    monkeypatch.setattr(harness, "apply_config", lambda cfg: None)
    monkeypatch.setattr(harness, "current_config_flags", lambda: {})
    monkeypatch.setattr(harness, "run_pipeline_once", fake_pipeline)
    monkeypatch.setattr(
        harness, "run_oracle",
        lambda verify, name, **kw: harness.OracleVerdict(
            True, "stability: running, no restarts", kw.get("window_s", 10)))

    scenario = {
        "id": "unhealthy_hang_002", "fault_class": "application",
        "frequency_tier": "high", "wait_seconds": 0,
        "container": {"image": "python:3.11-alpine"},
        "verify": {"type": "health_ok"},
    }
    return harness.run_scenario(scenario, "C4_calibrated", 0, verifier_wait=0,
                                writeback=writeback)
