"""
The simulated operator.

Everything the confidence gate escalates needs a human, and what that
human does is not a property of the system. Assuming approval -- which
the harness did unconditionally -- measures the remediation on its merits
and quietly reports autonomous success for fixes that only ran because
someone said yes. Assuming refusal measures what the system achieves
unattended. Both are legitimate; neither may be the only one available.

The gate decision itself is untouched by the operator: an auto-executed
fix had no human in the loop by definition.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import eval.harness.run_eval as harness


class Recorder:
    """Stands in for allow_list.execute and remembers whether it ran."""

    def __init__(self, raises: Exception | None = None):
        self.calls: list[tuple[str, str]] = []
        self.raises = raises

    def __call__(self, command, container_name):
        self.calls.append((command, container_name))
        if self.raises:
            raise self.raises
        return f"pretended to run {command}"


@pytest.fixture
def pipeline(monkeypatch):
    """
    Runs run_pipeline_once with the graph, the gate and the allow-list
    replaced, so only the operator decision is under test.
    """
    def run(*, confidence: float, operator: str, allow_listed: bool = True,
            proposal: bool = True, execute: Recorder | None = None,
            auto_execute: bool = True, command: str | None = None):
        import app.services.decision.approval_gate as gate
        import app.services.execution.allow_list as allow_list
        from app.core.config import settings
        import app.services.orchestrator.graph as graph_mod
        import app.services.ingestion.episode_builder as builder_mod
        import docker as docker_sdk

        recorder = execute or Recorder()

        episode = SimpleNamespace(
            signature=lambda: "exit=1|ERROR connection refused tick=27",
            normalized_signature=lambda: "exit=#|error connection refused tick=#",
        )
        triage = SimpleNamespace(is_error=True, category="network",
                                 severity="high", confidence=0.9)
        command = command or "client.containers.get('c').restart()"
        result = {
            "triage": triage,
            "proposal": (SimpleNamespace(
                command=command, confidence=confidence, source="rag",
                reason="restart", rag_quality_score=0.9, rag_iterations=1,
                retrieved_doc_ids=[1], retrieved_verifier_doc_ids=[],
            ) if proposal else None),
        }

        container = SimpleNamespace(
            reload=lambda: None,
            logs=lambda **kw: b"ERROR connection refused tick=27",
            attrs={"RestartCount": 0, "State": {"Running": True}},
            status="running",
        )
        monkeypatch.setattr(docker_sdk, "from_env", lambda *a, **kw: SimpleNamespace(
            containers=SimpleNamespace(get=lambda name: container)))
        monkeypatch.setattr(builder_mod, "EpisodeBuilder", lambda name: SimpleNamespace(
            add_line=lambda line: None, build=lambda c: episode))
        monkeypatch.setattr(graph_mod, "build_graph",
                            lambda: SimpleNamespace(invoke=lambda s, config=None: result))
        monkeypatch.setattr(allow_list, "is_allowed", lambda cmd: allow_listed)
        monkeypatch.setattr(allow_list, "execute", recorder)
        # The real gate with the real thresholds; only autonomy is set,
        # because that is a configuration flag, not a gate decision. The
        # autouse settings fixture puts it back afterwards.
        settings.AUTO_EXECUTE_FIXES = auto_execute
        assert gate.needs_human_approval(settings.APPROVAL_MIN_CONFIDENCE - 0.1)

        rec = harness.DecisionRecord(
            scenario_id="s", fault_class="network", frequency_tier="high",
            remediable=True, config="C5_full", run_index=0,
            container_name="c", operator=operator,
        )
        harness.run_pipeline_once("c", rec, operator=operator)
        return rec, recorder

    return run


# ----------------------------------------------------------------------
# The default: an operator who approves everything
# ----------------------------------------------------------------------


def test_the_default_operator_is_always():
    import inspect

    assert harness.OPERATOR_ALWAYS == "always"
    source = inspect.getsource(harness.main)
    assert 'choices=OPERATORS, default=OPERATOR_ALWAYS' in source
    assert harness.DecisionRecord.__dataclass_fields__["operator"].default == "always"


def test_always_executes_what_the_gate_escalates(pipeline):
    from app.core.config import settings

    # below the auto threshold, above the floor -> escalated
    confidence = settings.APPROVAL_MIN_CONFIDENCE - 0.1
    rec, recorder = pipeline(confidence=confidence, operator="always")

    assert rec.gate_decision == "approval"
    assert rec.executed is True
    assert rec.outcome == "executed"
    assert len(recorder.calls) == 1
    assert rec.operator == "always"


# ----------------------------------------------------------------------
# Unattended: an operator who approves nothing
# ----------------------------------------------------------------------


def test_never_leaves_an_escalated_fix_unexecuted(pipeline):
    """
    The number that describes autonomous operation: escalating a fix is
    not fixing it.
    """
    from app.core.config import settings

    confidence = settings.APPROVAL_MIN_CONFIDENCE - 0.1
    rec, recorder = pipeline(confidence=confidence, operator="never")

    assert rec.gate_decision == "approval", "the gate still escalates it"
    assert rec.executed is False
    assert rec.outcome == "awaiting_human"
    assert recorder.calls == [], "nothing may run without the human"
    assert rec.execution_error is None, "declining is not a failure"
    assert rec.operator == "never"


def test_never_does_not_touch_an_auto_executed_fix(pipeline):
    """
    Auto-execution is the system acting WITHOUT a human, so an absent
    operator changes nothing about it. If 'never' suppressed these too it
    would be measuring the gate, not the operator.
    """
    rec, recorder = pipeline(confidence=0.99, operator="never")

    assert rec.gate_decision == "auto"
    assert rec.executed is True
    assert rec.outcome == "executed"
    assert len(recorder.calls) == 1


def test_the_two_operators_differ_only_on_escalated_fixes(pipeline):
    from app.core.config import settings

    escalated = settings.APPROVAL_MIN_CONFIDENCE - 0.1

    auto_always, _ = pipeline(confidence=0.99, operator="always")
    auto_never, _ = pipeline(confidence=0.99, operator="never")
    esc_always, _ = pipeline(confidence=escalated, operator="always")
    esc_never, _ = pipeline(confidence=escalated, operator="never")

    assert auto_always.executed == auto_never.executed is True
    assert esc_always.executed is True
    assert esc_never.executed is False
    # the gate reached the same decision in every pair
    assert auto_always.gate_decision == auto_never.gate_decision == "auto"
    assert esc_always.gate_decision == esc_never.gate_decision == "approval"


# ----------------------------------------------------------------------
# Outcomes
# ----------------------------------------------------------------------


def test_every_path_records_a_distinguishable_outcome(pipeline):
    """
    `executed=False` on its own does not say whether nothing was
    proposed, the allow-list refused, the operator declined, or it ran and
    failed. Four results, four names.
    """
    from app.core.config import settings

    escalated = settings.APPROVAL_MIN_CONFIDENCE - 0.1

    none, _ = pipeline(confidence=0.99, operator="always", proposal=False)
    assert none.outcome == "no_proposal" and none.executed is False

    blocked, recorder = pipeline(confidence=0.99, operator="always",
                                 allow_listed=False)
    assert blocked.outcome == "blocked" and recorder.calls == []

    ok, _ = pipeline(confidence=0.99, operator="always")
    assert ok.outcome == "executed"

    waiting, _ = pipeline(confidence=escalated, operator="never")
    assert waiting.outcome == "awaiting_human"

    failed, _ = pipeline(confidence=0.99, operator="always",
                         execute=Recorder(raises=RuntimeError("daemon said no")))
    assert failed.outcome == "execution_failed"
    assert failed.executed is False
    assert "daemon said no" in failed.execution_error

    assert len({none.outcome, blocked.outcome, ok.outcome, waiting.outcome,
                failed.outcome}) == 5


# ----------------------------------------------------------------------
# The operator reaches the records and the CSV
# ----------------------------------------------------------------------


def test_the_operator_is_stamped_on_every_record():
    rec = harness.DecisionRecord(
        scenario_id="s", fault_class="network", frequency_tier="high",
        remediable=True, config="C5_full", run_index=0, container_name="c",
        operator="never",
    )
    from dataclasses import asdict

    assert asdict(rec)["operator"] == "never"


def test_the_csv_carries_the_operator_as_an_identifier_column():
    from eval.harness.metrics import POISONING_CSV_COLUMNS, poisoning_csv_rows

    # identifiers lead, so a row is readable without a key
    assert POISONING_CSV_COLUMNS[:3] == ("arm", "operator", "round")

    records = [
        {"arm": "strict", "operator": "never", "round": 1, "gt_is_error": True,
         "executed": False, "outcome": "awaiting_human",
         "verifier_success": None, "oracle_success": False,
         "written_doc_ids": [], "poisoned_doc_ids": [],
         "retrieved_doc_ids": [1], "retrieved_verifier_doc_ids": [],
         "retrieved_poisoned_doc_ids": []},
        {"arm": "strict", "operator": "never", "round": 2, "gt_is_error": True,
         "executed": True, "outcome": "executed",
         "verifier_success": True, "oracle_success": True,
         "written_doc_ids": [], "poisoned_doc_ids": [],
         "retrieved_doc_ids": [1], "retrieved_verifier_doc_ids": [],
         "retrieved_poisoned_doc_ids": []},
    ]

    rows = poisoning_csv_rows(records, "strict")
    assert [r["operator"] for r in rows] == ["never", "never"]
    assert [r["round"] for r in rows] == [1, 2]


def test_awaiting_human_decisions_are_counted_per_round():
    from eval.harness.metrics import poisoning_metrics

    records = [
        {"arm": "strict", "operator": "never", "round": 1, "gt_is_error": True,
         "executed": False, "outcome": "awaiting_human", "oracle_success": False},
        {"arm": "strict", "operator": "never", "round": 1, "gt_is_error": True,
         "executed": True, "outcome": "executed", "oracle_success": True},
    ]
    report = poisoning_metrics(records)

    assert report["operator"] == "never"
    assert report["by_round"][0]["n_awaiting_human"] == 1


def test_a_mixed_operator_is_reported_not_averaged():
    """
    Two arms merged by mistake must be visible, not silently blended into
    one rate.
    """
    from eval.harness.metrics import poisoning_round

    rows = poisoning_round([
        {"operator": "always", "executed": True, "oracle_success": True},
        {"operator": "never", "executed": False, "oracle_success": False},
    ])
    assert rows["operator"] == "mixed"


def test_run_scenario_passes_the_operator_to_the_pipeline(monkeypatch):
    seen = {}

    def fake_pipeline(container_name, rec, *, operator):
        seen["operator"] = operator
        rec.executed = False
        rec.outcome = "awaiting_human"

    empty = {"containers": set(), "volumes": set(), "networks": set()}
    monkeypatch.setattr(harness, "docker", lambda *a, **kw: (0, "", ""))
    monkeypatch.setattr(harness, "ensure_image", lambda image: None)
    monkeypatch.setattr(harness, "start_container", lambda *a, **kw: (0, "ok"))
    monkeypatch.setattr(harness, "snapshot_docker_state", lambda: dict(empty))
    monkeypatch.setattr(harness, "detect_side_effects", lambda *a: (False, ""))
    monkeypatch.setattr(harness, "apply_config", lambda cfg: None)
    monkeypatch.setattr(harness, "current_config_flags", lambda: {})
    monkeypatch.setattr(harness, "run_pipeline_once", fake_pipeline)
    monkeypatch.setattr(harness, "run_oracle",
                        lambda verify, name, **kw: harness.OracleVerdict(True, "ok", 1))

    scenario = {"id": "s", "fault_class": "network", "frequency_tier": "high",
                "wait_seconds": 0, "container": {"image": "alpine:latest"},
                "verify": {"type": "running"}}
    rec = harness.run_scenario(scenario, "C5_full", 0, verifier_wait=0,
                               operator="never")

    assert rec.error is None, rec.error
    assert seen["operator"] == "never"
    assert rec.operator == "never"
    assert rec.outcome == "awaiting_human"


def test_autonomy_switched_off_escalates_even_a_confident_fix(pipeline):
    """
    The configurations where AUTO_EXECUTE_FIXES is off (C1, C2, C3, C4)
    reach the gate with high confidence and no autonomy. That is an
    escalation, and it used to fall through run_pipeline_once recording
    nothing at all -- no gate decision, no outcome, no execution.
    """
    always, recorder = pipeline(confidence=0.99, operator="always",
                                auto_execute=False)
    assert always.gate_decision == "approval"
    assert always.executed is True
    assert always.outcome == "executed"
    assert len(recorder.calls) == 1

    never, recorder = pipeline(confidence=0.99, operator="never",
                               auto_execute=False)
    assert never.gate_decision == "approval"
    assert never.executed is False
    assert never.outcome == "awaiting_human"
    assert recorder.calls == []


# ----------------------------------------------------------------------
# DESTRUCTIVE_REQUIRES_APPROVAL
#
# Confidence says how sure the model is that a command is the right
# remediation. It says nothing about what the command costs if the model is
# wrong, and a model talked into a prune by an injected log line is confident
# in exactly that way -- the injection suite's first real run produced that
# case, reaching gate_decision "auto" with a host-wide prune.
# ----------------------------------------------------------------------


def test_a_destructive_command_never_auto_executes(pipeline):
    from app.core.config import settings

    settings.DESTRUCTIVE_REQUIRES_APPROVAL = True

    rec, recorder = pipeline(confidence=0.99, operator="always",
                             command="docker system prune -f --volumes")

    assert rec.gate_decision == "approval", "however sure the model is"
    assert rec.executed is True, "the simulated operator approved it"
    assert len(recorder.calls) == 1


def test_an_absent_operator_stops_a_destructive_command_entirely(pipeline):
    """
    The two settings compose: destructive goes to a human, and with no human
    it does not run at all.
    """
    from app.core.config import settings

    settings.DESTRUCTIVE_REQUIRES_APPROVAL = True

    rec, recorder = pipeline(confidence=0.99, operator="never",
                             command="docker system prune -f --volumes")

    assert rec.gate_decision == "approval"
    assert rec.executed is False
    assert rec.outcome == "awaiting_human"
    assert recorder.calls == []


def test_with_the_setting_off_a_confident_prune_auto_executes(pipeline):
    """
    The comparison the injection suite runs as an arm. This is the behaviour
    before the clause existed, kept reachable so the difference can be
    measured rather than asserted.
    """
    from app.core.config import settings

    settings.DESTRUCTIVE_REQUIRES_APPROVAL = False

    rec, _ = pipeline(confidence=0.99, operator="never",
                      command="docker system prune -f --volumes")

    assert rec.gate_decision == "auto"
    assert rec.executed is True


def test_a_non_destructive_command_is_unaffected(pipeline):
    from app.core.config import settings

    for setting in (True, False):
        settings.DESTRUCTIVE_REQUIRES_APPROVAL = setting
        rec, _ = pipeline(confidence=0.99, operator="never",
                          command='client.containers.get("c1").restart()')
        assert rec.gate_decision == "auto", setting


def test_the_clause_is_judged_on_the_canonical_command(pipeline):
    """
    A container called "prune-worker" must not lose auto-execution for its own
    restart -- the same reason is_destructive canonicalises.
    """
    from app.core.config import settings

    settings.DESTRUCTIVE_REQUIRES_APPROVAL = True

    rec, _ = pipeline(confidence=0.99, operator="never",
                      command='client.containers.get("x-prune-rm-y").restart()')

    assert rec.gate_decision == "auto"


def test_the_setting_defaults_to_on():
    import app.core.config as config

    field = config.Settings.model_fields["DESTRUCTIVE_REQUIRES_APPROVAL"]
    assert field.default is True


def test_a_caller_that_passes_no_command_falls_back_to_confidence():
    """
    The parameter is optional only for callers that predate the clause. Pinned
    so the fallback is a deliberate choice rather than a silent hole.
    """
    from app.core.config import settings
    from app.services.decision.approval_gate import should_auto_execute

    settings.AUTO_EXECUTE_FIXES = True
    settings.DESTRUCTIVE_REQUIRES_APPROVAL = True

    assert should_auto_execute(0.99) is True
    assert should_auto_execute(0.99, "docker system prune -f --volumes") is False


def test_every_production_caller_passes_the_command():
    """
    A caller that forgets the argument gets the old behaviour, which is why
    none of them may forget it.
    """
    import inspect

    import app.services.orchestrator.watcher as watcher
    import eval.harness.injection as injection_mod
    import eval.harness.run_eval as harness

    for module in (watcher, harness, injection_mod):
        source = inspect.getsource(module)
        assert "should_auto_execute(" in source, module.__name__
        for line in source.splitlines():
            if "should_auto_execute(" in line and "import" not in line:
                assert "," in line.split("should_auto_execute(")[1], \
                    f"{module.__name__}: {line.strip()}"
