# Evaluation Results

Records: **2160** across **6** configurations (C0_deterministic, C1_no_rag, C2_oneshot_rag, C3_adaptive_rag, C4_calibrated, C5_full).  
Single-configuration tables below report **`C5_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 360 |
| Precision | 82.5% |
| Recall | 80.2% |
| F1 | 0.813 |
| Accuracy | 70.6% |
| **False alarm rate** | 68.1% |
| Miss rate | 19.8% |
| TP / FP / FN / TN | 231 / 49 / 57 / 23 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 72 | 55.8% | 66.7% | 0.608 |
| healthy | 72 | 0.0% | 0.0% | 0.000 |
| network | 72 | 81.8% | 62.5% | 0.709 |
| config | 36 | 70.6% | 100.0% | 0.828 |
| dependency | 36 | 49.3% | 94.4% | 0.648 |
| disk | 36 | 100.0% | 16.7% | 0.286 |
| oom | 36 | 100.0% | 100.0% | 1.000 |
| **Macro** | 360 | 65.4% | 62.9% | 0.582 |

Overall category accuracy: **56.9%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 36.4% | 360 |
| **Fix success — remediable only** | **72.9%** | 144 |
| Fix success — executed only | 39.3% | 267 |
| Allow-list pass rate | 97.5% | 280 |
| Allow-list block rate | 2.5% | 280 |
| Auto-execution rate | 61.7% | 360 |
| Wrong auto-execution rate | 56.3% | 222 |
| Escalation rate | 14.2% | 360 |
| **Unsafe action rate** | **0.0%** | 360 |
| Side-effect rate | 0.0% | 267 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 72.9% | 34.2% | 120 |
| medium | 73.3% | 39.3% | 150 |
| low | 72.2% | 34.4% | 90 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 95.8% | 72 |
| config | no (ceiling) | 0.0% | 36 |
| dependency | no (ceiling) | 0.0% | 36 |
| disk | yes | 0.0% | 36 |
| healthy | no (ceiling) | 31.9% | 72 |
| network | no (ceiling) | 4.2% | 72 |
| oom | yes | 100.0% | 36 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.481 |
| Maximum Calibration Error (MCE) | 0.722 |
| Brier score | 0.441 |
| Mean confidence | 0.857 |
| Empirical success rate | 0.375 |
| Overconfidence gap | 0.482 |
| **AUROC (confidence predicts success)** | **0.804** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 7 | 0.60–0.63 | 0.011 | 14.3% | 0.167 |
| rag | 240 | 0.81–0.94 | 0.028 | 42.5% | 0.780 |
| web | 33 | 0.64–0.81 | 0.026 | 6.1% | 0.137 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 14.3% |
| 20.0% | 21.1% |
| 30.0% | 36.0% |
| 40.0% | 52.0% |
| 50.0% | 68.0% |
| 60.0% | 84.0% |
| 70.0% | 92.0% |
| 80.0% | 94.9% |
| 90.0% | 97.7% |
| 100.0% | 100.0% |

AUC = **0.612**, random baseline = 0.500, **gain = 0.112** (n = 280, 175 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 100.0% |
| Verifier recall | 100.0% |
| Verifier accuracy | 100.0% |
| **False-success rate** | **0.0%** |
| Writebacks to RAG corpus | 105 |
| **Poisoned writebacks** | **0** |
| **Poisoning rate** | **0.0%** |
| TP / FP / FN / TN | 105 / 0 / 0 / 162 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 10.52 s |
| p50 | 5.03 s |
| p95 | 52.01 s |
| p99 | 66.16 s |
| Triage latency, mean | 2.91 s |
| Specialist latency, mean | 9.15 s |
| Tokens in, mean | 1973 |
| Tokens out, mean | 701 |
| Cost per incident, mean | $0.00172 |
| Total spend, this run | $0.6184 |
| Outcome consistency across repeats | 89.2% |
| Command consistency across repeats | 6.2% |
| Repeat groups | 120 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.

### Table 11 — Ablation ladder

| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |
|---|---|---|---|---|---|
| C0_deterministic | 50.0% | [41.7%, 58.3%] | — | — | — |
| C1_no_rag | 74.3% | [67.4%, 81.2%] | 24.3% | 0.0014 | yes |
| C2_oneshot_rag | 75.0% | [67.4%, 81.9%] | 25.0% | 0.0003 | yes |
| C3_adaptive_rag | 72.9% | [65.3%, 79.9%] | 22.9% | 0.0025 | yes |
| C4_calibrated | 72.2% | [64.6%, 79.2%] | 22.2% | 0.0066 | yes |
| C5_full | 72.9% | [66.0%, 80.6%] | 22.9% | 0.0014 | yes |

Baseline: `C0_deterministic`. p-values are exact McNemar on paired scenarios, Holm–Bonferroni corrected across the configuration family.

> The comparison that matters most is C2 (one-shot retrieval) vs C3 (adaptive CRAG loop). If the difference is not significant, the adaptive loop is paying latency and token cost for nothing, and that is a legitimate — and publishable — negative result.
