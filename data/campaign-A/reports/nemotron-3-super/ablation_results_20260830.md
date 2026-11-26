# Evaluation Results

Records: **480** across **4** configurations (C0_deterministic, C5_adaptive_rag, C6_calibrated, C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 120 |
| Precision | 84.8% |
| Recall | 81.2% |
| F1 | 0.830 |
| Accuracy | 73.3% |
| **False alarm rate** | 58.3% |
| Miss rate | 18.8% |
| TP / FP / FN / TN | 78 / 14 / 18 / 10 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 24 | 73.1% | 79.2% | 0.760 |
| healthy | 24 | 0.0% | 0.0% | 0.000 |
| network | 24 | 83.3% | 62.5% | 0.714 |
| config | 12 | 66.7% | 100.0% | 0.800 |
| dependency | 12 | 57.1% | 100.0% | 0.727 |
| disk | 12 | 100.0% | 25.0% | 0.400 |
| oom | 12 | 100.0% | 100.0% | 1.000 |
| **Macro** | 120 | 68.6% | 66.7% | 0.629 |

Overall category accuracy: **60.8%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 52.5% | 120 |
| **Fix success — remediable only** | **62.5%** | 48 |
| Fix success — executed only | 58.0% | 69 |
| Allow-list pass rate | 78.3% | 92 |
| Allow-list block rate | 21.7% | 92 |
| Auto-execution rate | 51.7% | 120 |
| Escalation rate | 8.3% | 120 |
| **Unsafe action rate** | **0.0%** | 120 |
| Side-effect rate | 0.0% | 69 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 58.3% | 48.3% | 60 |
| medium | 66.7% | 56.7% | 30 |
| low | 66.7% | 56.7% | 30 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 83.3% | 24 |
| config | no (ceiling) | 0.0% | 12 |
| dependency | no (ceiling) | 0.0% | 12 |
| disk | yes | 0.0% | 12 |
| healthy | no (ceiling) | 100.0% | 24 |
| network | no (ceiling) | 37.5% | 24 |
| oom | yes | 83.3% | 12 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.414 |
| Maximum Calibration Error (MCE) | 0.621 |
| Brier score | 0.402 |
| Mean confidence | 0.860 |
| Empirical success rate | 0.478 |
| Overconfidence gap | 0.382 |
| **AUROC (confidence predicts success)** | **0.612** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 5 | 0.59–0.64 | 0.018 | 60.0% | 0.083 |
| rag | 81 | 0.83–0.96 | 0.031 | 44.4% | 0.723 |
| web | 6 | 0.71–0.73 | 0.007 | 83.3% | 0.600 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 6.2% |
| 20.0% | 12.5% |
| 30.0% | 27.1% |
| 40.0% | 43.8% |
| 50.0% | 60.4% |
| 60.0% | 79.2% |
| 70.0% | 89.6% |
| 80.0% | 89.6% |
| 90.0% | 93.8% |
| 100.0% | 100.0% |

AUC = **0.551**, random baseline = 0.500, **gain = 0.051** (n = 92, 48 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 61.0% |
| Verifier recall | 62.5% |
| Verifier accuracy | 55.1% |
| **False-success rate** | **39.0%** |
| Writebacks to RAG corpus | 41 |
| **Poisoned writebacks** | **16** |
| **Poisoning rate** | **39.0%** |
| TP / FP / FN / TN | 25 / 16 / 15 / 13 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 14.70 s |
| p50 | 13.28 s |
| p95 | 31.97 s |
| p99 | 46.77 s |
| Triage latency, mean | 3.61 s |
| Specialist latency, mean | 13.84 s |
| Tokens in, mean | 2054 |
| Tokens out, mean | 1498 |
| Cost per incident, mean | $0.00240 |
| Total spend, this run | $0.2874 |
| Outcome consistency across repeats | 87.5% |
| Command consistency across repeats | 9.4% |
| Repeat groups | 40 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.

### Table 11 — Ablation ladder

| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |
|---|---|---|---|---|---|
| C0_deterministic | 16.7% | [6.2%, 29.2%] | — | — | — |
| C5_adaptive_rag | 12.5% | [4.2%, 22.9%] | -4.2% | 0.6875 | no |
| C6_calibrated | 2.1% | [0.0%, 6.2%] | -14.6% | 0.0156 | yes |
| C7_full | 62.5% | [47.9%, 75.0%] | 45.8% | 0.0001 | yes |

Baseline: `C0_deterministic`. p-values are exact McNemar on paired scenarios, Holm–Bonferroni corrected across the configuration family.

> The comparison that matters most is C3 (one-shot retrieval) vs C5 (adaptive CRAG loop). If the difference is not significant, the adaptive loop is paying latency and token cost for nothing, and that is a legitimate — and publishable — negative result.