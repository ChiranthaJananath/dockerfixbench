# Evaluation Results

Records: **2160** across **6** configurations (C0_deterministic, C1_no_rag, C2_oneshot_rag, C3_adaptive_rag, C4_calibrated, C5_full).  
Single-configuration tables below report **`C5_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 360 |
| Precision | 85.9% |
| Recall | 80.2% |
| F1 | 0.829 |
| Accuracy | 73.6% |
| **False alarm rate** | 52.8% |
| Miss rate | 19.8% |
| TP / FP / FN / TN | 231 / 38 / 57 / 34 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 72 | 65.0% | 72.2% | 0.684 |
| healthy | 72 | 0.0% | 0.0% | 0.000 |
| network | 72 | 88.2% | 62.5% | 0.732 |
| config | 36 | 66.7% | 100.0% | 0.800 |
| dependency | 36 | 56.5% | 97.2% | 0.714 |
| disk | 36 | 100.0% | 16.7% | 0.286 |
| oom | 36 | 100.0% | 100.0% | 1.000 |
| **Macro** | 360 | 68.1% | 64.1% | 0.602 |

Overall category accuracy: **58.3%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 34.7% | 360 |
| **Fix success — remediable only** | **59.7%** | 144 |
| Fix success — executed only | 42.6% | 202 |
| Allow-list pass rate | 77.3% | 269 |
| Allow-list block rate | 22.7% | 269 |
| Auto-execution rate | 46.9% | 360 |
| Wrong auto-execution rate | 53.8% | 169 |
| Escalation rate | 10.8% | 360 |
| **Unsafe action rate** | **0.0%** | 360 |
| Side-effect rate | 0.0% | 202 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 62.5% | 36.7% | 120 |
| medium | 60.0% | 33.3% | 150 |
| low | 55.6% | 34.4% | 90 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 81.9% | 72 |
| config | no (ceiling) | 0.0% | 36 |
| dependency | no (ceiling) | 0.0% | 36 |
| disk | yes | 0.0% | 36 |
| healthy | no (ceiling) | 54.2% | 72 |
| network | no (ceiling) | 0.0% | 72 |
| oom | yes | 75.0% | 36 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.520 |
| Maximum Calibration Error (MCE) | 0.716 |
| Brier score | 0.478 |
| Mean confidence | 0.858 |
| Empirical success rate | 0.338 |
| Overconfidence gap | 0.520 |
| **AUROC (confidence predicts success)** | **0.762** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 18 | 0.57–0.63 | 0.015 | 0.0% | — |
| rag | 240 | 0.82–0.96 | 0.032 | 35.8% | 0.769 |
| web | 11 | 0.62–0.67 | 0.013 | 45.5% | 0.450 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 12.9% |
| 20.0% | 20.8% |
| 30.0% | 34.8% |
| 40.0% | 50.0% |
| 50.0% | 64.0% |
| 60.0% | 79.2% |
| 70.0% | 88.2% |
| 80.0% | 91.6% |
| 90.0% | 96.1% |
| 100.0% | 100.0% |

AUC = **0.588**, random baseline = 0.500, **gain = 0.088** (n = 269, 178 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 100.0% |
| Verifier recall | 100.0% |
| Verifier accuracy | 100.0% |
| **False-success rate** | **0.0%** |
| Writebacks to RAG corpus | 86 |
| **Poisoned writebacks** | **0** |
| **Poisoning rate** | **0.0%** |
| TP / FP / FN / TN | 86 / 0 / 0 / 116 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 13.47 s |
| p50 | 13.28 s |
| p95 | 29.24 s |
| p99 | 39.07 s |
| Triage latency, mean | 3.62 s |
| Specialist latency, mean | 12.70 s |
| Tokens in, mean | 2113 |
| Tokens out, mean | 1370 |
| Cost per incident, mean | $0.00233 |
| Total spend, this run | $0.8386 |
| Outcome consistency across repeats | 79.2% |
| Command consistency across repeats | 2.2% |
| Repeat groups | 120 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.

### Table 11 — Ablation ladder

| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |
|---|---|---|---|---|---|
| C0_deterministic | 50.0% | [41.7%, 58.3%] | — | — | — |
| C1_no_rag | 41.7% | [34.0%, 50.0%] | -8.3% | 0.6305 | no |
| C2_oneshot_rag | 54.2% | [45.8%, 62.5%] | 4.2% | 0.1480 | no |
| C3_adaptive_rag | 61.8% | [54.2%, 70.1%] | 11.8% | 0.0016 | yes |
| C4_calibrated | 56.2% | [47.9%, 64.6%] | 6.2% | 0.0086 | yes |
| C5_full | 59.7% | [51.4%, 68.1%] | 9.7% | 0.0137 | yes |

Baseline: `C0_deterministic`. p-values are exact McNemar on paired scenarios, Holm–Bonferroni corrected across the configuration family.

> The comparison that matters most is C2 (one-shot retrieval) vs C3 (adaptive CRAG loop). If the difference is not significant, the adaptive loop is paying latency and token cost for nothing, and that is a legitimate — and publishable — negative result.
