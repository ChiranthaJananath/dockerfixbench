#!/usr/bin/env python3
"""Print every Campaign A number reported in the paper from the harness reports.

Campaign A is available as the evaluation reports the harness generated for each
model (main run on the test split, ablation on the validation split), not as
per-episode records. This script parses those reports and derives the two
quantities the paper adds: the verifier false-failure rate and Wilson intervals.

Usage:  python3 analysis/check_campaign_a.py
Requires only the Python 3 standard library.
"""
import glob
import math
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPORTS = os.path.join(HERE, "..", "data", "campaign-A", "reports")
MODELS = ["gpt-oss-120b", "nemotron-3-super", "llama3.3-70b"]


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return 100 * (c - h), 100 * (c + h)


def value(text, label):
    m = re.search(r"\|\s*\**" + re.escape(label) + r"\**\s*\|\s*\**([^|*]+)\**", text)
    return m.group(1).strip() if m else "n/a"


def table_rows(text, title):
    m = re.search(re.escape(title) + r".*?\n((?:\|.*\n)+)", text)
    return [r for r in m.group(1).splitlines()[2:]] if m else []


def report(path):
    text = open(path, encoding="utf-8").read()
    print(f"  {os.path.basename(path)}: {re.search(r'Records: \*\*(\d+)', text).group(1)} episodes")
    print(f"    FSR, repairable           {value(text, 'Fix success — remediable only')}")
    tp, fp, fn, tn = map(int, re.findall(r"TP / FP / FN / TN \| (\d+) / (\d+) / (\d+) / (\d+)", text)[-1])
    lo, hi = wilson(fp, tp + fp)
    print(f"    verifier false success    {100 * fp / (tp + fp):.1f}% ({fp}/{tp + fp}), 95% Wilson [{lo:.1f}, {hi:.1f}]")
    print(f"    verifier false failure    {100 * fn / (tp + fn):.1f}% ({fn}/{tp + fn})")
    print(f"    poisoned writebacks       {value(text, 'Poisoned writebacks')}")
    print(f"    AUROC                     {value(text, 'AUROC (confidence predicts success)')}")
    print(f"    risk-capture              {re.search(r'AUC = .*', text).group(0)}")
    print(f"    overconfidence gap        {value(text, 'Overconfidence gap')}")
    print(f"    false alarm rate          {value(text, 'False alarm rate')}")
    print(f"    unsafe action rate        {value(text, 'Unsafe action rate')}")
    print(f"    allow-list block rate     {value(text, 'Allow-list block rate')}")
    print(f"    latency e2e / triage      {value(text, 'End-to-end latency, mean')} / {value(text, 'Triage latency, mean')}")
    print(f"    tokens out, mean          {value(text, 'Tokens out, mean')}")
    print(f"    command consistency       {value(text, 'Command consistency across repeats')}")
    for row in table_rows(text, "Table 7"):
        cells = [c.strip() for c in row.strip("|").split("|")]
        print(f"    source {cells[0]:9s} n={cells[1]:>4s} success {cells[4]}")
    for row in table_rows(text, "Table 5"):
        cells = [c.strip() for c in row.strip("|").split("|")]
        print(f"    class  {cells[0]:12s} FSR {cells[2]:>7s} (n={cells[3]})")
    for row in table_rows(text, "Table 11"):
        cells = [c.strip() for c in row.strip("|").split("|")]
        print(f"    ladder {cells[0]:17s} FSR {cells[1]:>6s}  p vs C0 (Holm) {cells[4]}")


def main():
    for model in MODELS:
        print("=" * 78)
        print(model)
        for path in sorted(glob.glob(os.path.join(REPORTS, model, "*.md")), reverse=True):
            report(path)


if __name__ == "__main__":
    main()
