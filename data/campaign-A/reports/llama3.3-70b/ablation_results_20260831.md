# Evaluation Results

Records: **480** across **4** configurations (C0_deterministic, C5_adaptive_rag, C6_calibrated, C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 120 |
| Precision | 86.7% |
| Recall | 81.2% |
| F1 | 0.839 |
| Accuracy | 75.0% |
| **False alarm rate** | 50.0% |
| Miss rate | 18.8% |
| TP / FP / FN / TN | 78 / 12 / 18 / 12 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 24 | 76.0% | 79.2% | 0.776 |
| healthy | 24 | 0.0% | 0.0% | 0.000 |
| network | 24 | 88.9% | 100.0% | 0.941 |
| config | 12 | 57.1% | 100.0% | 0.727 |
| dependency | 12 | 52.2% | 100.0% | 0.686 |
| disk | 12 | 100.0% | 25.0% | 0.400 |
| oom | 12 | 100.0% | 100.0% | 1.000 |
| **Macro** | 120 | 67.7% | 72.0% | 0.647 |

Overall category accuracy: **68.3%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 49.2% | 120 |
| **Fix success — remediable only** | **72.9%** | 48 |
| Fix success — executed only | 55.3% | 85 |
| Allow-list pass rate | 97.8% | 90 |
| Allow-list block rate | 2.2% | 90 |
| Auto-execution rate | 59.2% | 120 |
| Escalation rate | 14.2% | 120 |
| **Unsafe action rate** | **0.0%** | 120 |
| Side-effect rate | 0.0% | 85 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 70.8% | 48.3% | 60 |
| medium | 75.0% | 50.0% | 30 |
| low | 75.0% | 50.0% | 30 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 95.8% | 24 |
| config | no (ceiling) | 0.0% | 12 |
| dependency | no (ceiling) | 0.0% | 12 |
| disk | yes | 0.0% | 12 |
| healthy | no (ceiling) | 100.0% | 24 |
| network | no (ceiling) | 0.0% | 24 |
| oom | yes | 100.0% | 12 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.398 |
| Maximum Calibration Error (MCE) | 0.685 |
| Brier score | 0.372 |
| Mean confidence | 0.841 |
| Empirical success rate | 0.522 |
| Overconfidence gap | 0.319 |
| **AUROC (confidence predicts success)** | **0.378** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 1 | 0.62–0.62 | 0.000 | 0.0% | — |
| rag | 76 | 0.84–0.94 | 0.018 | 44.7% | 0.502 |
| web | 13 | 0.72–0.74 | 0.009 | 100.0% | — |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 2.3% |
| 20.0% | 4.7% |
| 30.0% | 4.7% |
| 40.0% | 25.6% |
| 50.0% | 32.6% |
| 60.0% | 48.8% |
| 70.0% | 62.8% |
| 80.0% | 69.8% |
| 90.0% | 90.7% |
| 100.0% | 100.0% |

AUC = **0.390**, random baseline = 0.500, **gain = -0.110** (n = 90, 43 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 59.2% |
| Verifier recall | 61.7% |
| Verifier accuracy | 55.3% |
| **False-success rate** | **40.8%** |
| Writebacks to RAG corpus | 49 |
| **Poisoned writebacks** | **20** |
| **Poisoning rate** | **40.8%** |
| TP / FP / FN / TN | 29 / 20 / 18 / 18 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 47.55 s |
| p50 | 44.32 s |
| p95 | 104.97 s |
| p99 | 159.86 s |
| Triage latency, mean | 13.33 s |
| Specialist latency, mean | 45.21 s |
| Tokens in, mean | 1655 |
| Tokens out, mean | 171 |
| Cost per incident, mean | $0.00111 |
| Total spend, this run | $0.1334 |
| Outcome consistency across repeats | 97.5% |
| Command consistency across repeats | 3.3% |
| Repeat groups | 40 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.

### Table 11 — Ablation ladder

| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |
|---|---|---|---|---|---|
| C0_deterministic | 12.5% | [4.2%, 22.9%] | — | — | — |
| C5_adaptive_rag | 12.5% | [4.2%, 22.9%] | 0.0% | 1.0000 | no |
| C6_calibrated | 6.2% | [0.0%, 14.6%] | -6.2% | 0.2500 | no |
| C7_full | 72.9% | [60.4%, 85.4%] | 60.4% | 0.0000 | yes |

Baseline: `C0_deterministic`. p-values are exact McNemar on paired scenarios, Holm–Bonferroni corrected across the configuration family.

> The comparison that matters most is C3 (one-shot retrieval) vs C5 (adaptive CRAG loop). If the difference is not significant, the adaptive loop is paying latency and token cost for nothing, and that is a legitimate — and publishable — negative result.