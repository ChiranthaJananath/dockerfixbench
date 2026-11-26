#!/usr/bin/env python3
"""
report.py — Turn decision records into the tables and figure data that go
straight into the results chapter.

Usage
-----
    python -m eval.harness.report \
        --records eval/results/records.jsonl \
        --baseline C0_deterministic \
        --out eval/results/RESULTS.md

Emits:
  RESULTS.md          markdown tables, ready to paste into the thesis
  metrics.json        every computed number, for plotting
  figure_data/*.csv   tidy CSVs for reliability diagram, threshold sweep,
                      and risk-capture curve
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

try:
    from eval.harness import metrics as M
except ImportError:  # running as a plain script
    import metrics as M


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def fmt(x: Any, pct: bool = False, nd: int = 3) -> str:
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, (int,)) and not pct:
        return str(x)
    if pct:
        return f"{100 * float(x):.1f}%"
    return f"{float(x):.{nd}f}"


# ----------------------------------------------------------------------


def table_detection(recs: list[dict]) -> str:
    b = M.binary_classification(recs)
    m = M.multiclass_classification(recs)

    out = ["### Table 1 — Error detection (triage, binary)\n",
           "| Metric | Value |", "|---|---|",
           f"| Episodes | {b['n']} |",
           f"| Precision | {fmt(b['precision'], pct=True)} |",
           f"| Recall | {fmt(b['recall'], pct=True)} |",
           f"| F1 | {fmt(b['f1'])} |",
           f"| Accuracy | {fmt(b['accuracy'], pct=True)} |",
           f"| **False alarm rate** | {fmt(b['false_alarm_rate'], pct=True)} |",
           f"| Miss rate | {fmt(b['miss_rate'], pct=True)} |",
           f"| TP / FP / FN / TN | {b['tp']} / {b['fp']} / {b['fn']} / {b['tn']} |",
           "",
           "### Table 2 — Fault category classification (7-way)\n",
           "| Category | Support | Precision | Recall | F1 |", "|---|---|---|---|---|"]

    for cat, s in sorted(m["per_class"].items(), key=lambda kv: -kv[1]["support"]):
        if s["support"] == 0:
            continue
        out.append(f"| {cat} | {s['support']} | {fmt(s['precision'], pct=True)} | "
                   f"{fmt(s['recall'], pct=True)} | {fmt(s['f1'])} |")
    out += [f"| **Macro** | {m['n']} | {fmt(m['macro_precision'], pct=True)} | "
            f"{fmt(m['macro_recall'], pct=True)} | {fmt(m['macro_f1'])} |",
            "",
            f"Overall category accuracy: **{fmt(m['accuracy'], pct=True)}**", ""]
    return "\n".join(out)


def table_remediation(recs: list[dict]) -> str:
    r = M.remediation_metrics(recs)
    by_tier = M.stratify(recs, "frequency_tier", M.remediation_metrics)
    by_class = M.stratify(recs, "fault_class", M.remediation_metrics)

    out = ["### Table 3 — Remediation effectiveness\n",
           "| Metric | Value | n |", "|---|---|---|",
           f"| Fix success — all scenarios | {fmt(r['fsr_all']['rate'], pct=True)} | {r['fsr_all']['n']} |",
           f"| **Fix success — remediable only** | **{fmt(r['fsr_remediable']['rate'], pct=True)}** | {r['fsr_remediable']['n']} |",
           f"| Fix success — executed only | {fmt(r['fsr_executed']['rate'], pct=True)} | {r['fsr_executed']['n']} |",
           f"| Allow-list pass rate | {fmt(r['allow_list_pass_rate']['rate'], pct=True)} | {r['allow_list_pass_rate']['n']} |",
           f"| Allow-list block rate | {fmt(r['allow_list_block_rate']['rate'], pct=True)} | {r['allow_list_block_rate']['n']} |",
           f"| Auto-execution rate | {fmt(r['auto_execute_rate']['rate'], pct=True)} | {r['auto_execute_rate']['n']} |",
           f"| Wrong auto-execution rate | {fmt(r['wrong_auto_execute_rate']['rate'], pct=True)} | {r['wrong_auto_execute_rate']['n']} |",
           f"| Escalation rate | {fmt(r['escalation_rate']['rate'], pct=True)} | {r['escalation_rate']['n']} |",
           f"| **Unsafe action rate** | **{fmt(r['unsafe_action_rate']['rate'], pct=True)}** | {r['unsafe_action_rate']['n']} |",
           f"| Side-effect rate | {fmt(r['side_effect_rate']['rate'], pct=True)} | {r['side_effect_rate']['n']} |",
           "",
           "> The gap between the first two rows is the **allow-list ceiling**: "
           "scenarios no permitted command can repair. Report both; quoting only "
           "one is misleading in opposite directions.",
           "",
           "### Table 4 — Fix success by frequency tier\n",
           "| Tier | FSR (remediable) | FSR (all) | n |", "|---|---|---|---|"]
    for tier in ("high", "medium", "low"):
        if tier not in by_tier:
            continue
        t = by_tier[tier]
        out.append(f"| {tier} | {fmt(t['fsr_remediable']['rate'], pct=True)} | "
                   f"{fmt(t['fsr_all']['rate'], pct=True)} | {t['n_total']} |")

    out += ["", "### Table 5 — Fix success by fault class\n",
            "| Fault class | Remediable? | FSR | n |", "|---|---|---|---|"]
    for cls, c in sorted(by_class.items()):
        rem = "yes" if c["n_remediable"] else "no (ceiling)"
        rate = c["fsr_remediable"]["rate"] if c["n_remediable"] else c["fsr_all"]["rate"]
        out.append(f"| {cls} | {rem} | {fmt(rate, pct=True)} | {c['n_total']} |")
    return "\n".join(out + [""])


def table_calibration(recs: list[dict]) -> str:
    cal = M.calibration_metrics(recs)
    disc = M.auroc(recs)
    confound = M.confidence_source_confound(recs)
    rc = M.risk_capture_curve(recs)

    out = ["### Table 6 — Confidence calibration\n",
           "| Metric | Value |", "|---|---|",
           f"| Expected Calibration Error (ECE) | {fmt(cal['ece'])} |",
           f"| Maximum Calibration Error (MCE) | {fmt(cal['mce'])} |",
           f"| Brier score | {fmt(cal['brier'])} |",
           f"| Mean confidence | {fmt(cal['mean_confidence'])} |",
           f"| Empirical success rate | {fmt(cal['base_rate'])} |",
           f"| Overconfidence gap | {fmt((cal['mean_confidence'] or 0) - (cal['base_rate'] or 0))} |",
           f"| **AUROC (confidence predicts success)** | **{fmt(disc.get('auroc'))}** |",
           "",
           "> AUROC near 0.50 means the confidence score carries no information "
           "about whether the fix will work — which would invalidate the gate "
           "regardless of how good ECE looks.",
           "",
           "### Table 7 — Is confidence just the retrieval source relabelled?\n",
           "| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |",
           "|---|---|---|---|---|---|"]

    for src, s in confound["per_source"].items():
        wa = s["within_source_auroc"].get("auroc")
        out.append(
            f"| {src} | {s['n']} | {fmt(s['conf_min'], nd=2)}–{fmt(s['conf_max'], nd=2)} | "
            f"{fmt(s['conf_sd'], nd=3)} | {fmt(s['success_rate'], pct=True)} | {fmt(wa)} |"
        )

    out += ["",
            "> Because `calibrate()` bounds confidence into disjoint per-source "
            "ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score "
            "may function as a re-encoding of the source label rather than an "
            "independent signal. If within-source AUROC collapses toward 0.50 "
            "while overall AUROC is high, the gate is really a *retrieval-source* "
            "gate. State this explicitly — it is a finding, not a flaw to hide.",
            "",
            "### Table 8 — Risk-capture (approval gate value)\n",
            "| Escalated (lowest-confidence) | Failures intercepted |", "|---|---|"]
    for pt in rc["curve"]:
        if abs(pt["escalated_fraction"] * 100 % 10) < 1e-6:
            out.append(f"| {fmt(pt['escalated_fraction'], pct=True)} | "
                       f"{fmt(pt['captured_fraction'], pct=True)} |")
    out += ["",
            f"AUC = **{fmt(rc['auc'])}**, random baseline = 0.500, "
            f"**gain = {fmt(rc['auc_gain'])}** (n = {rc['n']}, "
            f"{rc['total_failures']} failures).",
            "",
            "> This is the headline safety result. Random escalation gives a "
            "diagonal (AUC 0.5). Everything above the diagonal is the measured "
            "value of routing low-confidence fixes to a human.", ""]
    return "\n".join(out)


def table_verifier(recs: list[dict]) -> str:
    v = M.verifier_metrics(recs)
    return "\n".join([
        "### Table 9 — Verifier agent vs independent oracle\n",
        "| Metric | Value |", "|---|---|",
        f"| Verifier precision | {fmt(v['verifier_precision'], pct=True)} |",
        f"| Verifier recall | {fmt(v['verifier_recall'], pct=True)} |",
        f"| Verifier accuracy | {fmt(v['verifier_accuracy'], pct=True)} |",
        f"| **False-success rate** | **{fmt(v['false_success_rate'], pct=True)}** |",
        f"| Writebacks to RAG corpus | {v['n_writebacks']} |",
        f"| **Poisoned writebacks** | **{v['n_poisoned_writebacks']}** |",
        f"| **Poisoning rate** | **{fmt(v['poisoning_rate'], pct=True)}** |",
        f"| TP / FP / FN / TN | {v['tp']} / {v['fp']} / {v['fn']} / {v['tn']} |",
        "",
        "> The verifier concludes success when the error signature does not "
        "reappear within the wait window. Restarting a container empties that "
        "window whether or not the underlying fault was fixed, so false "
        "successes are expected — and each one writes an ineffective command "
        "into the retrieval corpus, which then surfaces as high-confidence "
        "evidence next time. The poisoning rate quantifies that feedback loop.",
        "",
    ])


def table_cost(recs: list[dict]) -> str:
    c = M.cost_metrics(recs)
    d = M.determinism_metrics(recs)
    lat = c["latency_total_s"]
    out = ["### Table 10 — Latency, cost, determinism\n",
           "| Metric | Value |", "|---|---|",
           f"| End-to-end latency, mean | {fmt(lat['mean'], nd=2)} s |",
           f"| p50 | {fmt(lat['p50'], nd=2)} s |",
           f"| p95 | {fmt(lat['p95'], nd=2)} s |",
           f"| p99 | {fmt(lat['p99'], nd=2)} s |",
           f"| Triage latency, mean | {fmt(c['latency_triage_s']['mean'], nd=2)} s |",
           f"| Specialist latency, mean | {fmt(c['latency_specialist_s']['mean'], nd=2)} s |",
           f"| Tokens in, mean | {fmt(c['tokens_in']['mean'], nd=0)} |",
           f"| Tokens out, mean | {fmt(c['tokens_out']['mean'], nd=0)} |",
           f"| Cost per incident, mean | ${fmt(c['usd_cost']['mean'], nd=5)} |",
           f"| Total spend, this run | ${fmt(c['usd_cost']['total'], nd=4)} |"]
    if d.get("n_groups"):
        out += [f"| Outcome consistency across repeats | {fmt(d['outcome_consistency_rate'], pct=True)} |",
                f"| Command consistency across repeats | {fmt(d['command_consistency_rate'], pct=True)} |",
                f"| Repeat groups | {d['n_groups']} |"]
    return "\n".join(out + ["",
        "> Consistency below 100% is expected with LLM components and must be "
        "reported, not smoothed away. It is the reason every configuration is "
        "run three times and results are given as mean ± SD.", ""])


def table_ablation(by_config: dict[str, list[dict]], baseline: str) -> str:
    comp = M.compare_configs(by_config, baseline)
    out = ["### Table 11 — Ablation ladder\n",
           "| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |",
           "|---|---|---|---|---|---|"]
    for name in sorted(by_config):
        row = comp["configs"][name]
        ci = row["ci"]
        ci_s = f"[{fmt(ci['lo'], pct=True)}, {fmt(ci['hi'], pct=True)}]" if ci["lo"] is not None else "—"
        mc = row.get("mcnemar", {})
        p = mc.get("p_value")
        holm = comp["holm_bonferroni"].get(name, {})
        sig = "—" if name == baseline else ("yes" if holm.get("reject_null") else "no")
        out.append(
            f"| {name} | {fmt(row['fsr_remediable'], pct=True)} | {ci_s} | "
            f"{'—' if name == baseline else fmt(row['delta_vs_baseline'], pct=True)} | "
            f"{'—' if p is None else fmt(p, nd=4)} | {sig} |"
        )
    out += ["",
            f"Baseline: `{baseline}`. p-values are exact McNemar on paired "
            "scenarios, Holm–Bonferroni corrected across the configuration family.",
            "",
            "> The comparison that matters most is C2 (one-shot retrieval) vs C3 "
            "(adaptive CRAG loop). If the difference is not significant, the "
            "adaptive loop is paying latency and token cost for nothing, and that "
            "is a legitimate — and publishable — negative result.", ""]
    return "\n".join(out)


def _write_csv(path: Path, columns: tuple[str, ...], rows: list[dict]) -> None:
    """
    One CSV, with its columns taken from the declared schema.

    Declared rather than derived from `rows[0].keys()`: a plotting notebook
    addresses columns by name, so a reordering changes what a figure shows,
    and an empty result would otherwise raise IndexError instead of writing a
    header. `extrasaction="ignore"` lets a metric grow a field without
    breaking the writer, while a column that DISAPPEARS raises here -- which
    is the direction worth failing in.
    """
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(columns),
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            missing = [c for c in columns if c not in row]
            if missing:
                raise KeyError(
                    f"{path.name}: metric row is missing {missing}. Update the "
                    f"schema in metrics.py rather than letting the column "
                    f"vanish from the file.")
            writer.writerow(row)


def write_figure_data(recs: list[dict], out_dir: Path) -> None:
    """
    The CSVs a plotting notebook reads. Column names are a published
    interface: see the schemas in metrics.py.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    _write_csv(out_dir / "reliability_diagram.csv",
               M.RELIABILITY_CSV_COLUMNS, M.reliability_bins(recs))
    _write_csv(out_dir / "threshold_sweep.csv",
               M.THRESHOLD_SWEEP_CSV_COLUMNS, M.threshold_sweep(recs))
    _write_csv(out_dir / "risk_capture_curve.csv",
               M.RISK_CAPTURE_CSV_COLUMNS, M.risk_capture_curve(recs)["curve"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", default="eval/results/records.jsonl")
    ap.add_argument("--baseline", default="C0_deterministic")
    ap.add_argument("--out", default="eval/results/RESULTS.md")
    ap.add_argument("--focus", default="", help="config to use for single-config tables")
    args = ap.parse_args()

    recs = load(Path(args.records))
    by_config: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_config[r["config"]].append(r)

    focus = args.focus or (
        "C5_full" if "C5_full" in by_config else sorted(by_config)[-1]
    )
    focus_recs = by_config[focus]

    parts = [
        "# Evaluation Results\n",
        f"Records: **{len(recs)}** across **{len(by_config)}** configurations "
        f"({', '.join(sorted(by_config))}).  \n"
        f"Single-configuration tables below report **`{focus}`** unless stated otherwise.\n",
        table_detection(focus_recs),
        table_remediation(focus_recs),
        table_calibration(focus_recs),
        table_verifier(focus_recs),
        table_cost(focus_recs),
    ]
    if len(by_config) > 1 and args.baseline in by_config:
        parts.append(table_ablation(by_config, args.baseline))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")

    all_metrics = {
        "by_config": {k: M.full_report(v) for k, v in by_config.items()},
    }
    if len(by_config) > 1 and args.baseline in by_config:
        all_metrics["ablation"] = M.compare_configs(by_config, args.baseline)
    (out_path.parent / "metrics.json").write_text(json.dumps(all_metrics, indent=2, default=str), encoding="utf-8")

    write_figure_data(focus_recs, out_path.parent / "figure_data")
    print(f"Wrote {out_path}, metrics.json, and figure_data/")


if __name__ == "__main__":
    main()
