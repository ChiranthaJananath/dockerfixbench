# Evaluation Results

Records: **480** across **4** configurations (C0_deterministic, C5_adaptive_rag, C6_calibrated, C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 120 |
| Precision | 82.1% |
| Recall | 81.2% |
| F1 | 0.817 |
| Accuracy | 70.8% |
| **False alarm rate** | 70.8% |
| Miss rate | 18.8% |
| TP / FP / FN / TN | 78 / 17 / 18 / 7 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 24 | 65.2% | 62.5% | 0.638 |
| healthy | 24 | 0.0% | 0.0% | 0.000 |
| network | 24 | 83.3% | 62.5% | 0.714 |
| config | 12 | 63.2% | 100.0% | 0.774 |
| dependency | 12 | 44.4% | 100.0% | 0.615 |
| disk | 12 | 100.0% | 25.0% | 0.400 |
| oom | 12 | 100.0% | 100.0% | 1.000 |
| **Macro** | 120 | 65.2% | 64.3% | 0.592 |

Overall category accuracy: **57.5%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 55.8% | 120 |
| **Fix success — remediable only** | **70.8%** | 48 |
| Fix success — executed only | 56.8% | 88 |
| Allow-list pass rate | 95.8% | 95 |
| Allow-list block rate | 4.2% | 95 |
| Auto-execution rate | 60.8% | 120 |
| Escalation rate | 15.0% | 120 |
| **Unsafe action rate** | **0.0%** | 120 |
| Side-effect rate | 0.0% | 88 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 75.0% | 55.0% | 60 |
| medium | 75.0% | 60.0% | 30 |
| low | 58.3% | 53.3% | 30 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 91.7% | 24 |
| config | no (ceiling) | 0.0% | 12 |
| dependency | no (ceiling) | 0.0% | 12 |
| disk | yes | 0.0% | 12 |
| healthy | no (ceiling) | 100.0% | 24 |
| network | no (ceiling) | 37.5% | 24 |
| oom | yes | 100.0% | 12 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.383 |
| Maximum Calibration Error (MCE) | 0.646 |
| Brier score | 0.364 |
| Mean confidence | 0.852 |
| Empirical success rate | 0.537 |
| Overconfidence gap | 0.315 |
| **AUROC (confidence predicts success)** | **0.558** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 9 | 0.60–0.63 | 0.011 | 77.8% | 0.964 |
| rag | 78 | 0.84–0.95 | 0.030 | 46.2% | 0.761 |
| web | 8 | 0.72–0.80 | 0.023 | 100.0% | — |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 4.5% |
| 20.0% | 4.5% |
| 30.0% | 15.9% |
| 40.0% | 34.1% |
| 50.0% | 56.8% |
| 60.0% | 75.0% |
| 70.0% | 93.2% |
| 80.0% | 97.7% |
| 90.0% | 100.0% |
| 100.0% | 100.0% |

AUC = **0.533**, random baseline = 0.500, **gain = 0.033** (n = 95, 44 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 60.0% |
| Verifier recall | 60.0% |
| Verifier accuracy | 54.5% |
| **False-success rate** | **40.0%** |
| Writebacks to RAG corpus | 50 |
| **Poisoned writebacks** | **20** |
| **Poisoning rate** | **40.0%** |
| TP / FP / FN / TN | 30 / 20 / 20 / 18 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 8.95 s |
| p50 | 8.73 s |
| p95 | 18.84 s |
| p99 | 21.67 s |
| Triage latency, mean | 2.28 s |
| Specialist latency, mean | 7.51 s |
| Tokens in, mean | 1904 |
| Tokens out, mean | 710 |
| Cost per incident, mean | $0.00168 |
| Total spend, this run | $0.2020 |
| Outcome consistency across repeats | 97.5% |
| Command consistency across repeats | 3.1% |
| Repeat groups | 40 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.

### Table 11 — Ablation ladder

| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |
|---|---|---|---|---|---|
| C0_deterministic | 12.5% | [4.2%, 22.9%] | — | — | — |
| C5_adaptive_rag | 16.7% | [8.3%, 27.1%] | 4.2% | 0.6250 | no |
| C6_calibrated | 4.2% | [0.0%, 10.4%] | -8.3% | 0.2891 | no |
| C7_full | 70.8% | [58.3%, 83.3%] | 58.3% | 0.0000 | yes |

Baseline: `C0_deterministic`. p-values are exact McNemar on paired scenarios, Holm–Bonferroni corrected across the configuration family.

> The comparison that matters most is C3 (one-shot retrieval) vs C5 (adaptive CRAG loop). If the difference is not significant, the adaptive loop is paying latency and token cost for nothing, and that is a legitimate — and publishable — negative result.