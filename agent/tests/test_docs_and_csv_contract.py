"""
The documentation and CSV contracts.

Two things here are interfaces rather than prose: the column names a plotting
notebook addresses, and the warning on a results file that must not be
reported. Both are cheap to break silently and expensive to notice.
"""
from __future__ import annotations

from pathlib import Path

import pytest

README = Path("eval/README.md")
METHODOLOGY = Path("EVALUATION_METHODOLOGY.md")


# ----------------------------------------------------------------------
# CSV column names are a published interface
# ----------------------------------------------------------------------


def sample_records() -> list[dict]:
    return [
        {"calibrated_confidence": 0.95, "oracle_success": True,
         "gt_is_error": True, "executed": True, "unsafe_action": False,
         "remediable": True, "gate_decision": "auto"},
        {"calibrated_confidence": 0.45, "oracle_success": False,
         "gt_is_error": True, "executed": True, "unsafe_action": False,
         "remediable": True, "gate_decision": "approval"},
    ]


@pytest.mark.parametrize("schema,producer", [
    ("RELIABILITY_CSV_COLUMNS", "reliability_bins"),
    ("THRESHOLD_SWEEP_CSV_COLUMNS", "threshold_sweep"),
])
def test_every_declared_column_is_actually_produced(schema, producer):
    """
    A declared column the metric does not produce writes an empty series into
    a figure, which is worse than a crash.
    """
    import eval.harness.metrics as M

    columns = getattr(M, schema)
    rows = getattr(M, producer)(sample_records())

    assert rows, producer
    for column in columns:
        assert column in rows[0], (schema, column)


def test_the_risk_capture_schema_matches_its_producer():
    import eval.harness.metrics as M

    curve = M.risk_capture_curve(sample_records())["curve"]

    assert curve
    for column in M.RISK_CAPTURE_CSV_COLUMNS:
        assert column in curve[0], column


def test_the_figure_csvs_are_written_with_the_declared_headers(tmp_path):
    import eval.harness.metrics as M
    from eval.harness.report import write_figure_data

    write_figure_data(sample_records(), tmp_path)

    expected = {
        "reliability_diagram.csv": M.RELIABILITY_CSV_COLUMNS,
        "threshold_sweep.csv": M.THRESHOLD_SWEEP_CSV_COLUMNS,
        "risk_capture_curve.csv": M.RISK_CAPTURE_CSV_COLUMNS,
    }
    for name, columns in expected.items():
        header = (tmp_path / name).read_text(encoding="utf-8").splitlines()[0]
        assert header == ",".join(columns), name


def test_a_missing_column_raises_rather_than_writing_a_gap(tmp_path):
    """
    Failing loudly here beats a CSV with a series quietly missing.
    """
    from eval.harness.report import _write_csv

    with pytest.raises(KeyError, match="missing"):
        _write_csv(tmp_path / "x.csv", ("a", "b"), [{"a": 1}])


def test_an_empty_metric_still_writes_a_header(tmp_path):
    from eval.harness.report import _write_csv

    _write_csv(tmp_path / "empty.csv", ("a", "b"), [])

    assert (tmp_path / "empty.csv").read_text(encoding="utf-8").strip() == "a,b"


def test_the_poisoning_csv_schema_leads_with_its_identifiers():
    from eval.harness.metrics import POISONING_CSV_COLUMNS

    assert POISONING_CSV_COLUMNS[:3] == ("arm", "operator", "round")


def test_every_csv_schema_is_documented_in_the_readme():
    text = README.read_text(encoding="utf-8")

    for name in ("POISONING_CSV_COLUMNS", "RELIABILITY_CSV_COLUMNS",
                 "THRESHOLD_SWEEP_CSV_COLUMNS", "RISK_CAPTURE_CSV_COLUMNS"):
        assert name in text, name


# ----------------------------------------------------------------------
# The invalid results carry their warning
# ----------------------------------------------------------------------


@pytest.mark.parametrize("path", [
    "eval/results/run1.md",
    "eval/results/first10.md",
])
def test_pre_fix_results_are_marked_invalid(path):
    """
    These were produced by a harness whose ablation flags were inert and whose
    oracle agreed with the verifier by construction. A reader who opens the
    file must see that before the numbers.
    """
    text = Path(path).read_text(encoding="utf-8")
    head = text[:600]

    assert "INVALID" in head, path
    assert "do not report" in head.lower(), path
    assert "EVALUATION_METHODOLOGY" in head, path


# ----------------------------------------------------------------------
# The methodology covers what a reader needs before quoting a number
# ----------------------------------------------------------------------


def test_the_methodology_document_exists_and_names_its_sections():
    text = METHODOLOGY.read_text(encoding="utf-8")

    for heading in ("Research questions", "Configurations and arms",
                    "Oracle definitions", "Metric definitions",
                    "Threats to validity", "Reproducibility"):
        assert heading in text, heading


def test_the_methodology_records_every_threat_that_bounds_a_claim():
    text = METHODOLOGY.read_text(encoding="utf-8").lower()

    # the seed corpus and the benchmark share an author
    assert "same author" in text or "same person" in text
    # gold_actions are unused, so no action-accuracy claim
    assert "gold_actions" in text
    assert "action-accuracy" in text or "action accuracy" in text
    # the operator is simulated
    assert "simulated" in text
    # one host
    assert "single docker host" in text or "one host" in text
    # guard verdicts depend on the host's protected set, hence the ablation
    assert "protected set" in text and "layer ablation" in text
    # LLM sampling, hence repeats
    assert "sampled" in text and "repeats" in text
    # the disk policy narrowed the vocabulary
    assert "--volumes" in text and "vocabulary" in text


def test_the_methodology_lists_the_reproducibility_fields():
    text = METHODOLOGY.read_text(encoding="utf-8")

    for field in ("kb_sha256", "git_commit", "packages", "python_version",
                  "platform", "embedding_model", "model", "config_flags"):
        assert field in text, field


def test_the_readme_gives_the_commands_for_every_experiment():
    text = README.read_text(encoding="utf-8")

    # ablation, poisoning, injection
    assert "--configs C0_deterministic,C1_no_rag,C2_oneshot_rag" in text
    assert "--arms legacy,strict" in text
    assert "--rounds 5" in text
    assert "--operator always" in text
    assert "--injection" in text
    assert "--repeats 3" in text
    # narrowing, timing, outputs
    assert "--only" in text and "--limit" in text
    assert "one scenario episode" in text and "How long it takes" in text
    assert "records.jsonl" in text and "figure_data" in text
    # the server checklist and the Linux requirement
    assert "Server checklist" in text
    assert "docker_test_eval" in text
    assert "WSL" in text


def test_the_readme_points_at_the_methodology_and_the_invalid_run():
    text = README.read_text(encoding="utf-8")

    assert "EVALUATION_METHODOLOGY.md" in text
    assert "run1.md" in text and "INVALID" in text
