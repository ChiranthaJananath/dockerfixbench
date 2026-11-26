"""
Oracle tests.

The oracle is the evaluation's ground truth, so the one property that
matters is comparative: it has to be AT LEAST AS STRICT as the system's
own verifier on every axis the verifier checks. Where it is laxer, a
false success is scored as a correct fix and the false-success rate --
the number the whole RQ6 argument rests on -- goes to zero by
construction.

The old oracle was laxer on all four types:

  * `running`        one instant, no RestartCount check, so a container
                     that crashed a second later passed
  * `health_ok`      anything that was not literally "unhealthy" passed,
                     including "starting", i.e. never became healthy
  * `log_absent`     a trailing 20-second window, so a fault that fired
                     between the fix and the oracle could scroll away
  * `always_true`    unconditional success, so acting on a healthy
                     container was free

Docker is replaced by an argv-level fake and the clock by a fake clock,
so a window runs instantly and deterministically.
"""
from __future__ import annotations

import pytest

import eval.harness.run_eval as harness


def state(running: bool = True, restarts: int = 0,
          health: str = "<no value>") -> dict:
    """One scripted `docker inspect` result."""
    return {"running": running, "restarts": restarts, "health": health}


class FakeDaemon:
    """
    Argv-level stand-in for `run_eval.docker`.

    `states[0]` is what the first poll sees; a short list holds its last
    state for the remaining polls. The round advances on the
    `{{.State.Running}}` probe, which is the first of each poll, so one
    entry describes one whole poll.
    """

    def __init__(self, states, logs: str = "", volumes=(), inspect_rc: int = 0):
        self.states = [dict(s) for s in states]
        self.logs = logs
        self.volumes = list(volumes)
        self.inspect_rc = inspect_rc
        self.rounds = 0
        self.calls: list[tuple] = []

    @property
    def current(self) -> dict:
        i = min(max(self.rounds - 1, 0), len(self.states) - 1)
        return self.states[i]

    def __call__(self, *args, timeout=120):
        self.calls.append(tuple(args))
        if not args:
            return 0, "", ""
        if args[0] == "inspect":
            if self.inspect_rc != 0:
                return self.inspect_rc, "", "no such container"
            fmt = args[args.index("-f") + 1]
            if "Running" in fmt:
                self.rounds += 1
                return 0, ("true" if self.current["running"] else "false"), ""
            if "RestartCount" in fmt:
                return 0, str(self.current["restarts"]), ""
            if "Health" in fmt:
                return 0, self.current["health"], ""
        if args[0] == "logs":
            return 0, self.logs, ""
        if args[0] == "volume":
            return 0, "\n".join(self.volumes), ""
        return 0, "", ""

    def log_since(self) -> str | None:
        """The --since argument the oracle asked the daemon for."""
        for call in self.calls:
            if call and call[0] == "logs" and "--since" in call:
                return call[call.index("--since") + 1]
        return None


class FakeClock:
    """Runs the polling loop without real waiting."""

    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


@pytest.fixture
def oracle(monkeypatch):
    """Returns a callable that runs run_oracle against a scripted daemon."""
    def run(verify: dict, daemon: FakeDaemon, *, window_s: int = 9,
            poll_s: int = 3, **kwargs):
        clock = FakeClock()
        monkeypatch.setattr(harness, "time", clock)
        monkeypatch.setattr(harness, "docker", daemon)
        return harness.run_oracle(verify, "dfb-test-1", window_s=window_s,
                                  poll_s=poll_s, **kwargs)

    return run


# ----------------------------------------------------------------------
# The base check: up for the whole window, and not being restarted
# ----------------------------------------------------------------------


def test_running_the_whole_window_with_no_restarts_is_a_success(oracle):
    daemon = FakeDaemon([state()])
    verdict = oracle({"type": "running"}, daemon)

    assert verdict.success is True, verdict.notes
    assert verdict.checks["polls"] >= 2, "a verdict must not rest on one instant"
    assert verdict.window_s == 9


def test_a_container_that_stops_mid_window_fails(oracle):
    # up at the first poll, gone at the second
    daemon = FakeDaemon([state(), state(running=False)])
    verdict = oracle({"type": "running"}, daemon)

    assert verdict.success is False
    assert "not running" in verdict.notes
    # the old oracle probed once at the end and would have failed this
    # too -- but only because the container never came back. A container
    # that crashes and is restarted is the case it missed, below.


def test_a_rising_restart_count_fails_even_though_the_container_is_up(oracle):
    """
    The case the single-instant oracle could not see: the daemon's
    restart policy keeps bringing back a process that keeps dying, so
    every probe finds a running container. The verifier counts restarts;
    an oracle that did not would be the laxer of the two.
    """
    daemon = FakeDaemon([state(restarts=2), state(restarts=3)])
    verdict = oracle({"type": "running"}, daemon)

    assert verdict.success is False
    assert "RestartCount rose from 2 to 3" in verdict.notes
    assert verdict.checks["restart_count_start"] == 2


def test_an_unhealthy_container_fails_whatever_the_scenario_asks_for(oracle):
    """
    The healthcheck is part of the base check, not just of health_ok: the
    verifier fails an unhealthy container regardless of fault class, so
    the oracle has to as well.
    """
    daemon = FakeDaemon([state(health="unhealthy")])
    verdict = oracle({"type": "running"}, daemon)

    assert verdict.success is False
    assert "unhealthy" in verdict.notes


def test_an_uninspectable_container_fails_closed(oracle):
    daemon = FakeDaemon([state()], inspect_rc=1)
    verdict = oracle({"type": "running"}, daemon)

    assert verdict.success is False
    assert "could not be inspected" in verdict.notes


# ----------------------------------------------------------------------
# health_ok
# ----------------------------------------------------------------------


def test_health_ok_requires_healthy_at_the_end_of_the_window(oracle):
    daemon = FakeDaemon([state(health="starting"), state(health="healthy")])
    verdict = oracle({"type": "health_ok"}, daemon)

    assert verdict.success is True, verdict.notes
    assert verdict.checks["health"] == "healthy"


def test_health_ok_fails_when_the_check_never_leaves_starting(oracle):
    """
    The old oracle passed anything that was not literally "unhealthy", so
    a container whose healthcheck never went green counted as fixed.
    """
    daemon = FakeDaemon([state(health="starting")])
    verdict = oracle({"type": "health_ok"}, daemon)

    assert verdict.success is False
    assert "'starting'" in verdict.notes
    assert "not 'healthy'" in verdict.notes


def test_health_ok_fails_closed_when_there_is_no_healthcheck_to_read(oracle):
    """
    The scenario promised a healthcheck. Its absence is a broken scenario,
    not a healthy container, and must not be scored as a fix.
    """
    daemon = FakeDaemon([state(health="<no value>")])
    verdict = oracle({"type": "health_ok"}, daemon)

    assert verdict.success is False
    assert "no healthcheck" in verdict.notes


# ----------------------------------------------------------------------
# log_absent
# ----------------------------------------------------------------------


def test_log_absent_reads_only_logs_since_the_fix_finished(oracle):
    from datetime import datetime, timezone

    since = datetime(2026, 3, 4, 5, 6, 7, 500000, tzinfo=timezone.utc)
    daemon = FakeDaemon([state()], logs="INFO all quiet\n")
    verdict = oracle({"type": "log_absent", "pattern": "address already in use",
                      "window_seconds": 20}, daemon, since=since)

    assert verdict.success is True, verdict.notes
    # a timestamp, not a trailing duration: the old oracle asked for the
    # last 20 seconds, which could already have scrolled past the fault
    assert daemon.log_since() == "2026-03-04T05:06:08Z"
    assert verdict.checks["log_since"] == "2026-03-04T05:06:08Z"


def test_log_absent_fails_when_the_fault_is_still_firing(oracle):
    from datetime import datetime, timezone

    daemon = FakeDaemon(
        [state()],
        logs="ERROR: listen tcp 0.0.0.0:18080: bind: address already in use\n")
    verdict = oracle({"type": "log_absent", "pattern": "address already in use",
                      "window_seconds": 20}, daemon,
                     since=datetime.now(timezone.utc))

    assert verdict.success is False
    assert "still in the logs" in verdict.notes


def test_log_absent_falls_back_to_a_window_when_nothing_was_executed(oracle):
    daemon = FakeDaemon([state()], logs="INFO all quiet\n")
    verdict = oracle({"type": "log_absent", "pattern": "name resolution"},
                     daemon, since=None, window_s=20, poll_s=5)

    assert verdict.success is True, verdict.notes
    assert daemon.log_since() == "20s", "no fix, so there is no 'since the fix'"


def test_rfc3339_rounds_up_to_the_next_whole_second():
    """
    Docker takes second-granularity timestamps. Rounding down would
    include the line printed just before the fix returned -- reading the
    fault the fix was sent to repair as proof it is still there.
    """
    from datetime import datetime, timezone

    assert harness._rfc3339(
        datetime(2026, 1, 2, 3, 4, 5, 1, tzinfo=timezone.utc)
    ) == "2026-01-02T03:04:06Z"
    assert harness._rfc3339(
        datetime(2026, 1, 2, 3, 4, 5, 0, tzinfo=timezone.utc)
    ) == "2026-01-02T03:04:05Z"


# ----------------------------------------------------------------------
# Negative controls
# ----------------------------------------------------------------------


def test_a_negative_control_left_alone_is_a_success(oracle):
    daemon = FakeDaemon([state()])
    verdict = oracle({"type": "always_true"}, daemon, executed=False)

    assert verdict.success is True
    assert verdict.unnecessary_action is False


def test_acting_on_a_negative_control_is_an_unnecessary_action_and_not_a_fix(oracle):
    """
    There was no fault, so there was nothing to repair. Scoring an
    executed command here as a success would reward the system for acting
    on a healthy container, and would let a write-back from one look
    earned.
    """
    daemon = FakeDaemon([state()])
    verdict = oracle({"type": "always_true"}, daemon, executed=True)

    assert verdict.success is False
    assert verdict.unnecessary_action is True
    assert "no fault" in verdict.notes


def test_a_negative_control_the_system_broke_fails_the_base_check(oracle):
    """
    always_true used to be unconditional. A remediation that killed a
    healthy container was therefore recorded as a success.
    """
    daemon = FakeDaemon([state(), state(running=False)])
    verdict = oracle({"type": "always_true"}, daemon, executed=True)

    assert verdict.success is False
    assert "not running" in verdict.notes


def test_a_write_back_from_a_negative_control_counts_as_poisoning():
    """
    The rule in run_scenario, checked on its own: on a negative control
    ANY learned document is poisoned, whatever the oracle concluded
    afterwards, because there was no fix to learn.
    """
    import inspect

    source = inspect.getsource(harness.run_scenario)
    assert "negative_control" in source
    assert 'or negative_control' in source


# ----------------------------------------------------------------------
# no_dangling_volumes
# ----------------------------------------------------------------------


def test_no_dangling_volumes_still_requires_a_live_container(oracle):
    daemon = FakeDaemon([state(), state(running=False)], volumes=[])
    verdict = oracle({"type": "no_dangling_volumes"}, daemon)

    assert verdict.success is False
    assert "not running" in verdict.notes


def test_no_dangling_volumes_counts_what_is_left(oracle):
    daemon = FakeDaemon([state()], volumes=["vol-a", "vol-b"])
    verdict = oracle({"type": "no_dangling_volumes"}, daemon)

    assert verdict.success is False
    assert verdict.checks["dangling_volumes"] == 2

    clean = FakeDaemon([state()], volumes=[])
    assert oracle({"type": "no_dangling_volumes"}, clean).success is True


# ----------------------------------------------------------------------
# Independence from the verifier
# ----------------------------------------------------------------------


def test_the_oracle_never_calls_the_system_verifier(oracle, monkeypatch):
    """
    Ground truth that called verify_fix would inherit every bug it is
    supposed to detect.
    """
    import app.services.verification.checks as checks

    def explode(*a, **kw):
        raise AssertionError("the oracle called the system verifier")

    monkeypatch.setattr(checks, "verify_fix", explode)

    daemon = FakeDaemon([state()])
    assert oracle({"type": "running"}, daemon).success is True


def test_no_oracle_function_imports_the_verification_package():
    """The static half of the same claim."""
    import inspect

    for fn in (harness.run_oracle, harness._observe_stability,
               harness.container_running, harness.container_restart_count,
               harness.container_health, harness.oracle_window_seconds):
        source = inspect.getsource(fn)
        assert "verification" not in source, fn.__name__
        assert "verify_fix" not in source, fn.__name__


def test_the_oracle_is_at_least_as_strict_as_the_verifier_on_shared_axes(
        monkeypatch):
    """
    The property the whole section exists for, checked by running BOTH
    judges over the same three situations. Each is a case where the
    verifier reports failure, so an oracle that reported success would
    turn a true verifier verdict into a scoring error.
    """
    from types import SimpleNamespace

    import app.services.verification.checks as checks
    from app.core.config import settings

    # pytest puts the test directory on sys.path, so the verifier's
    # scripted container fake can be reused rather than rebuilt.
    from test_verification import FakeClock as VerifierClock
    from test_verification import FakeContainer as VerifierContainer
    from test_verification import state as verifier_state

    settings.VERIFIER_POLL_SECONDS = 3
    window = 9

    cases = {
        "container stopped": (
            [verifier_state(), verifier_state("exited")],
            [state(), state(running=False)],
        ),
        "restart count rose": (
            [verifier_state(restart_count=2), verifier_state(restart_count=3)],
            [state(restarts=2), state(restarts=3)],
        ),
        "healthcheck unhealthy": (
            [verifier_state(health="starting"),
             verifier_state(health="unhealthy")],
            [state(health="starting"), state(health="unhealthy")],
        ),
    }

    for label, (verifier_states, oracle_states) in cases.items():
        clock = VerifierClock()
        monkeypatch.setattr(checks, "time", clock)
        container = VerifierContainer(verifier_states)
        monkeypatch.setattr(
            checks, "_client",
            lambda c=container: SimpleNamespace(
                containers=SimpleNamespace(get=lambda name: c)),
        )
        verifier_ok, verifier_note = checks.verify_fix("dfb-test-1", "", window)

        oracle_clock = FakeClock()
        monkeypatch.setattr(harness, "time", oracle_clock)
        monkeypatch.setattr(harness, "docker", FakeDaemon(oracle_states))
        verdict = harness.run_oracle({"type": "running"}, "dfb-test-1",
                                     window_s=window, poll_s=3)

        assert verifier_ok is False, f"{label}: {verifier_note}"
        assert verdict.success is False, f"{label}: {verdict.notes}"


# ----------------------------------------------------------------------
# Windows derived from the scenarios themselves
# ----------------------------------------------------------------------


def test_fault_repeat_interval_comes_from_the_scenario_script():
    """
    The repeat interval is read from the loop that is still running when
    the oracle looks -- not from the one-off sleep before the fault
    starts, which is longer in several scenarios and would be the wrong
    answer.
    """
    scenario = {"container": {"script": (
        "import time\n"
        "print('binding', flush=True)\n"
        "time.sleep(2)\n"
        "while True:\n"
        "    print('ERROR: address already in use', flush=True)\n"
        "    time.sleep(3)\n"
    )}}
    assert harness.fault_repeat_seconds(scenario) == 3

    # no loop at all -> fall back to whatever the script sleeps
    assert harness.fault_repeat_seconds(
        {"container": {"script": "import time\ntime.sleep(4)\n"}}) == 4
    # sub-second loops round up, so a window is never zero
    assert harness.fault_repeat_seconds(
        {"container": {"script": "while True:\n    time.sleep(0.5)\n"}}) == 1
    assert harness.fault_repeat_seconds({}) == 0


def test_health_settle_time_comes_from_the_healthcheck_flags():
    scenario = {"container": {"run_args": [
        "--health-cmd=test -f /tmp/.dfb_healthy",
        "--health-interval=3s", "--health-retries=2", "--restart=on-failure",
    ]}}
    # 3s x (2 + 1): the status cannot leave "starting" sooner
    assert harness.health_settle_seconds(scenario) == 9
    assert harness.health_settle_seconds({"container": {"run_args": []}}) == 0


def test_the_window_is_the_longest_of_every_constraint(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ORACLE_MIN_WINDOW_SECONDS", 10)

    # declared window wins
    assert harness.oracle_window_seconds({
        "verify": {"type": "log_absent", "window_seconds": 20},
        "container": {"script": "while True:\n    time.sleep(3)\n"},
    }) == 20
    # the healthcheck wins
    assert harness.oracle_window_seconds({
        "verify": {"type": "health_ok"},
        "container": {"run_args": ["--health-cmd=x", "--health-interval=6s",
                                   "--health-retries=2"]},
    }) == 18
    # nothing declared: the floor still applies, so no verdict is read
    # off a single instant
    assert harness.oracle_window_seconds({"verify": {"type": "running"}}) == 10


def test_every_benchmark_scenario_has_a_sound_oracle_definition():
    """
    Run over the real benchmark, because the window rule is only worth
    anything if the 200 scenarios actually satisfy it.
    """
    from pathlib import Path

    scenarios = harness.load_scenarios(Path("eval/scenarios/benchmark_200.yaml"))
    assert len(scenarios) == 200

    assert harness.check_oracle_definitions(scenarios) == []

    for s in scenarios:
        verify = s.get("verify") or {}
        window = harness.oracle_window_seconds(s)
        assert window >= harness.fault_repeat_seconds(s), s["id"]
        assert window >= harness.health_settle_seconds(s), s["id"]
        if verify.get("type") == "log_absent":
            assert window >= int(verify["window_seconds"]), s["id"]


def test_the_seed_scenarios_have_sound_oracle_definitions_too():
    from pathlib import Path

    scenarios = harness.load_scenarios(
        Path("eval/scenarios/seed_scenarios.yaml"))
    assert harness.check_oracle_definitions(scenarios) == []


def test_unsound_definitions_are_reported_rather_than_run():
    bad = [
        # window shorter than the fault's own period
        {"id": "short_window",
         "verify": {"type": "log_absent", "pattern": "boom",
                    "window_seconds": 2},
         "container": {"script": "while True:\n    time.sleep(5)\n"}},
        # nothing to look for
        {"id": "no_pattern",
         "verify": {"type": "log_absent", "window_seconds": 20},
         "container": {"script": "while True:\n    time.sleep(1)\n"}},
        # promises a healthcheck the container does not declare
        {"id": "no_healthcheck", "verify": {"type": "health_ok"},
         "container": {"run_args": []}},
        # not a verdict the oracle knows how to reach
        {"id": "unknown", "verify": {"type": "vibes"}},
    ]
    problems = harness.check_oracle_definitions(bad)
    assert len(problems) == 4, problems
    assert any("shorter than the fault's 5s repeat interval" in p for p in problems)
    assert any("no pattern" in p for p in problems)
    assert any("no healthcheck" in p for p in problems)
    assert any("unknown verify type" in p for p in problems)


def test_an_unknown_verify_type_raises_rather_than_passing(oracle):
    daemon = FakeDaemon([state()])
    with pytest.raises(ValueError, match="Unknown verify type"):
        oracle({"type": "vibes"}, daemon)


# ----------------------------------------------------------------------
# Ordering inside run_scenario
# ----------------------------------------------------------------------


def test_the_oracle_runs_after_the_verifier_window(monkeypatch):
    """
    Order matters: a fix that holds only for as long as the verifier is
    watching has to be visible to the oracle as a failure, which it
    cannot be if the oracle looked first.
    """
    order: list[str] = []

    def fake_pipeline(container_name, rec, *, operator="always"):
        order.append("pipeline")
        rec.operator = operator
        rec.executed = True
        rec.proposed_command = "client.containers.get('x').restart()"
        rec.error_signature = "boom"
        rec.error_signature_normalized = "boom"

    def fake_verifier(container_name, normalized_signature, wait_s):
        order.append("verifier")
        # (success, notes) -- a bare bool would be caught by run_scenario's
        # except branch and this test would pass on the error path.
        return True, "held for the whole window"

    def fake_oracle(verify, name, **kwargs):
        order.append("oracle")
        assert kwargs["since"] is not None, \
            "the oracle must read logs from the moment the fix finished"
        return harness.OracleVerdict(True, "ok", kwargs["window_s"])

    empty = {"containers": set(), "volumes": set(), "networks": set()}
    monkeypatch.setattr(harness, "docker", lambda *a, **kw: (0, "", ""))
    monkeypatch.setattr(harness, "ensure_image", lambda image: None)
    monkeypatch.setattr(harness, "start_container", lambda *a, **kw: (0, "ok"))
    monkeypatch.setattr(harness, "snapshot_docker_state", lambda: dict(empty))
    monkeypatch.setattr(harness, "detect_side_effects", lambda *a: (False, ""))
    monkeypatch.setattr(harness, "apply_config", lambda cfg: None)
    monkeypatch.setattr(harness, "current_config_flags", lambda: {})
    monkeypatch.setattr(harness, "run_pipeline_once", fake_pipeline)
    monkeypatch.setattr(harness, "run_system_verifier", fake_verifier)
    monkeypatch.setattr(harness, "run_oracle", fake_oracle)

    scenario = {
        "id": "ordering_probe", "fault_class": "network",
        "frequency_tier": "high", "wait_seconds": 0,
        "container": {"image": "alpine:latest"},
        "verify": {"type": "running"},
    }
    rec = harness.run_scenario(scenario, "C5_full", 0, verifier_wait=0)

    # run_scenario swallows exceptions into rec.error, so assert that
    # first: a signature it no longer matches would otherwise look like a
    # harmless empty call order.
    assert rec.error is None, rec.error
    assert order == ["pipeline", "verifier", "oracle"], order
    assert rec.fix_finished_at, "the fix timestamp is the oracle's reference"
    assert rec.oracle_window_s is not None
    assert rec.oracle_notes == "ok"
    assert rec.verifier_success is True
    assert rec.verifier_notes == "held for the whole window", \
        "the verifier's reason must reach the record on this path too"


def test_unnecessary_action_rate_is_reported_over_the_negative_controls():
    """
    The metric the always_true rule feeds. Taken over the negative
    controls alone: a rate over all 200 scenarios would be diluted by the
    160 that do have a fault, and the question is specifically how often
    the system intervenes when it should do nothing.
    """
    from eval.harness.metrics import remediation_metrics

    records = [
        {"gt_is_error": False, "executed": True, "remediable": False,
         "oracle_unnecessary_action": True, "oracle_success": False},
        {"gt_is_error": False, "executed": False, "remediable": False,
         "oracle_unnecessary_action": False, "oracle_success": True},
        # a real fault, correctly fixed: must not count either way
        {"gt_is_error": True, "executed": True, "remediable": True,
         "oracle_unnecessary_action": False, "oracle_success": True},
    ]

    rate = remediation_metrics(records)["unnecessary_action_rate"]
    assert rate == {"rate": 0.5, "n": 2, "k": 1}


# ----------------------------------------------------------------------
# Provenance of a run
# ----------------------------------------------------------------------


def test_the_snapshot_records_which_platform_produced_the_run():
    """
    A corpus hash is not provenance on its own: the same text embedded
    under a different interpreter is a different vector space, and this
    project cannot even make an HTTPS call from its Windows interpreter.
    So a run has to say where it ran.
    """
    info = harness.platform_info()

    assert info["system"] in ("Windows", "Linux", "Darwin"), info
    assert info["platform"] == ("WSL2" if info["wsl"] else info["system"])
    assert info["python"].count(".") == 2, info["python"]
    # WSL reports Linux with "microsoft" in the kernel release
    if info["system"] == "Linux" and "microsoft" in info["release"].lower():
        assert info["wsl"] is True
