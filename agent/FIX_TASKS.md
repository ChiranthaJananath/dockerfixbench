# Fix Tasks — Evaluation, Ablation, Poisoning, Security

Work through the tasks **in order, one at a time**. After each task:
1. show me the diff and a short summary,
2. run `python -m eval.harness.run_eval --dry-run --limit 3` (and any tests),
3. make a git commit with message `fix(taskN): ...`,
4. wait for my OK before starting the next task.

**Order: 1, 2, 3, 4, 5, 7, 6, 8.** Task 7 comes before Task 6: the
injection suite exists to attack the protections Task 7 adds, so running
it first would only measure the unhardened system.

General rules:
- Never connect to or modify the live database `docker_test`. Evaluation uses `docker_test_eval` only.
- Do not change the database schema (no new columns). Use `document_meta` for extra tags.
- Every new setting goes into `app/core/config.py` (`Settings` class) with a default, never `os.environ`.
- With all new flags at their defaults, live behaviour must stay the same (except Tasks 5 and 6, which are intended changes).

## Server checklist

Four things to get right before this runs anywhere other than one
developer's laptop. Each one is a way the system is dangerous, not a
preference.

1. **Set `API_KEY`** in `.env`. `/actions` executes Docker commands on the
   host and the app mounts the Docker socket, so anything that can reach the
   API has root on the host through it. With no key the application refuses
   to start; `ALLOW_NO_AUTH=true` overrides that and should not be used on a
   server.
2. **Set `PROTECTED_NAMES` to the names that server actually uses.** It is
   matched EXACTLY and `PROTECTED_PREFIXES` as a prefix, so `pgvector` does
   not protect a container called `my-pgvector-5433`. Add
   `--label protect=true` when creating anything that must survive a prune:
   a label survives renaming, a name does not.
3. **Bind Postgres to `127.0.0.1`.** `"5432:5432"` publishes on every
   interface, so on a box with a public IP the database is reachable from
   the internet with whatever password is in the compose file. Same for the
   app's own port: put a reverse proxy with TLS in front if it must be
   reachable.
4. **Run on Linux, not native Windows.** The Windows interpreter aborts on
   any outbound HTTPS (see below), so the LLM and the web search cannot
   work there at all.

---

Real runs happen in **WSL**, not on Windows: the Windows `.venv`
interpreter aborts on any outbound HTTPS (`OPENSSL_Uplink: no
OPENSSL_Applink`), which `except Exception` cannot catch. Same `uv.lock`,
venv at `~/dfb-venv`, Docker via Docker Desktop's WSL integration,
Postgres at `localhost:5433`.

---

## The tagged code: `eval-v1`

All eight tasks are done, the test suite is green (474 tests), and the
12-episode ablation ladder agrees with the independent oracle on every
episode. That state is tagged **`eval-v1`**, and it is **the code used for
all reported results**: any number quoted from this benchmark must come from
a run whose recorded `git_commit` is `eval-v1` or a descendant of it.
`EVALUATION_METHODOLOGY.md` §5.8 says why the earlier runs cannot be quoted --
a sub-second log-window leak made the verifier reject fixes that had worked.

The tag is not a release. It fixes a reference point, so that "the system"
means one thing across the ablation ladder, the poisoning rounds and the
injection suite, which are run on different days and take hours each. Without
it, a mid-run fix silently turns one experiment into two.

---

## Task 1 — Knowledge base snapshot + database guard

**Status: done — `f0bcaa9`.** Two deliberate changes to the spec below:
the hash covers `namespace|source|document_meta|content` (not just
`namespace|source|content`), and the snapshot also records
`embedding_model`, `git_commit`, `packages`, `python_version` and
`platform` (`1e7e993`, `18e71d2`) — a corpus hash is not reproducibility
if the embedder or the interpreter that produced it is unknown. The
database name is parsed with SQLAlchemy's `make_url`, so a `?sslmode=...`
in the URL cannot break the `_eval` check.

File: `eval/harness/run_eval.py`

1. Add a function `snapshot_kb(path)` that reads all rows of `vector_documents` (via `SessionLocal` and `app.models.document.Document`), ordered by `id`, and writes JSON with:
   - `total` (row count), `by_source` (count per `source`), `by_namespace` (count per `namespace`),
   - `sha256` of all rows (`namespace|source|content` concatenated in id order),
   - `database` (database name from `settings.DATABASE_URL`, no password), `timestamp`.
2. Call it once at the start of a real (non-dry) run. Save to `eval/results/kb_snapshot_<timestamp>.json`.
3. Add field `kb_sha256` to `DecisionRecord` and fill it in every record.
4. Safety guard: at startup, if the database name does **not** end with `_eval`, exit with an error. Add flag `--allow-live-db` to override.

---

## Task 2 — Fix the ablation switches (most important)

> The configs were renumbered later: the ladder is now C0, C1, C2, C3, C4,
> C5 with no gaps. The task text below quotes the original names (C0, C1,
> C3, C5, C6, C7) because that is what was asked for at the time; the
> settings behind each one are unchanged.

**Status: done — `ce16ae7`.** `--dry-run` cannot prove this, so the proof
is 24 call-counting tests in `tests/test_ablation.py` (LLMs, `retrieve()`,
the relevance scorer and `web_search` replaced by counting doubles):
C0 makes 0 LLM and 0 retrieval calls, C1 calls the LLM with 0 retrievals
and no deterministic shortcut, C3 makes exactly 1 retrieval with 0
scorer calls, C5 is a positive control, and running C7 then C1 leaves
`AUTO_EXECUTE_FIXES` false. Each record also carries `config_flags`, read
back off `settings` after `apply_config()`, so a reset that failed to
take is visible in the data instead of having to be inferred.

Problem: `apply_config()` writes unknown keys to `os.environ`, and nothing reads them. `USE_LLM`, `ABLATION_DISABLE_RETRIEVAL` and `ENABLE_VERIFIER_WRITEBACK` do not exist in the app, so C0, C1 and C3 run the same pipeline.

1. In `app/core/config.py` add:
   - `USE_LLM: bool = True`
   - `ABLATION_DISABLE_RETRIEVAL: bool = False`
   - `ENABLE_VERIFIER_WRITEBACK: bool = True`
2. `USE_LLM=False` (C0):
   - `app/services/triage/triage_agent.py`: skip the LLM, use `_keyword_fallback(episode)`.
   - `app/services/specialists/base.py`: skip `adaptive_retrieve` and the LLM; use `deterministic_fix(episode)` with source `"fallback"`.
   - `app/services/rag/relevance_scorer.py` and any query rewrite: must not call the LLM.
3. `ABLATION_DISABLE_RETRIEVAL=True` (C1):
   - `app/services/rag/adaptive_rag.py`: at the top of `adaptive_retrieve`, return `RAGOutcome(context="(retrieval disabled)", source="none", quality=0.0, iterations=0)`. No `retrieve()`, no web search.
   - `base.py`: when source is `"none"`, still call the LLM (do **not** take the deterministic shortcut).
   - Calibrator: treat `"none"` like `"fallback"` (already the default for unknown sources; just confirm).
4. `ENABLE_VERIFIER_WRITEBACK=False`: `verifier_agent.py` must skip `_write_back_to_rag`.
5. Fix `apply_config()`:
   - First reset all ablation-related settings to their defaults (so values from a previous config, e.g. `AUTO_EXECUTE_FIXES=True` from C7, do not leak into the next one).
   - Then apply overrides. If a key does not exist on `settings`, **raise an error** (no `os.environ` fallback).
6. Add a check: record `rag_source` per record, and print a warning if C0, C1 and C3 produce identical `rag_source` distributions on the same scenarios.

---

## Task 3 — One shared, stricter verifier

**Status: done — `1bdfd10`, refined by `de11520`.** Deviations from the
spec below, both deliberate:

- `verify_fix(container_name, signature, window_s)` takes the **raw**
  signature, not the normalised one. It matches only the signature's
  fault-announcing lines — chosen by error level or `ERROR_KEYWORDS`,
  with the `exit=<code>|` prefix stripped and the last line as a fallback
  — and normalisation collapses every newline into a space, which is the
  structure those lines are told apart by. Matching the whole signature
  failed a fix exactly when it worked: the signature is the last three log
  lines, so a restarted container reprinting `INFO starting api server`
  read as the error coming back (`de11520`).
- successes must be **consecutive**: a failure resets the count to 0, so
  success/success/failure/success counts as 1, not 3.
- a healthcheck still `"starting"` at the final poll is a failure — the
  container is not dead yet, which is not the same as recovered.

Problem: live verifier only checks whether the first 80 chars of the last raw log line reappear in 30 s. A restart passes this even if nothing is fixed. The eval harness has its own copy (`run_system_verifier`), so it doesn't measure the deployed code.

1. Create `app/services/verification/checks.py` with `verify_fix(container_name, normalized_signature, window_s) -> (success: bool, notes: str)`. Success only if **all** are true:
   - container is running for the **whole** window (poll every ~3 s),
   - health status is never `unhealthy` during the window (if a healthcheck exists),
   - `RestartCount` did not increase during the window,
   - the **normalized** signature (use `episode.normalized_signature()` logic, last line) does not appear in post-fix logs.
2. Live verifier (`verifier_agent.py`) and eval (`run_system_verifier` in `run_eval.py`) must **both** call `verify_fix`. Delete the duplicated heuristic.
3. Pass the normalized signature from `watcher.py` and `api/v1/actions.py` (keep the raw one for `FixOutcome` logging only).
4. Write-back only after N successes: add `VERIFIER_MIN_SUCCESSES: int = 2`. Count `FixOutcome` rows with the same category + normalized signature + command and `success=True`. Write back only when the count reaches N.

---

## Task 4 — Safe write-back (no raw log text, provenance, undo)

**Status: done — `ceed612`, plus `9344bcb` (the `web` band) and `3de2ee0`
(this file's band correction).** Two additions beyond the spec, both
requested: a destructive command is never written back even when it is
allow-listed and verified (`is_destructive()` in `protection.py` covers
prune/rm/rmi/remove/delete/destroy/wipe/truncate/purge/drop and phrases
like `--volumes`, `volume rm`, `down -v`), and the penalty is applied
**before** any `max_distance` cutoff so ordering and filtering agree, with
the raw distance kept for logging. `canonical_command()` replaces the
per-run container name with `<container>`, without which the dedup key
would differ every round: the real corpus held 20 rows that collapse to
15 distinct bodies and **3** documents under the new key.
`scripts/cleanup_verifier_docs.py` lists (and with `--delete` removes) the
old raw-text documents; the 20 found in `docker_test` were exported to
`eval/results/evidence/legacy_verifier_docs_docker_test.json` (`3b58aa7`)
before deletion.

File: `app/services/verification/verifier_agent.py`, `app/services/rag/retriever.py`

1. Never store raw log text. The write-back document contains only:
   - category, container exit code,
   - error keywords extracted from a **fixed allow-list** of known phrases (e.g. `connection refused`, `out of memory`, `no space left on device`, `permission denied`, `address already in use`, `module not found` …; put the list in one constant),
   - the executed command (must be on the allow-list).
2. `document_meta` = `verifier|<category>|<sha1 of normalized signature>|<command>` so docs can be found later.
3. Deduplicate: if a verifier doc with the same meta already exists, don't insert another.
4. Undo: when verification **fails** for category + signature hash + command, delete matching verifier docs.
5. Retrieval weighting: in `retrieve()`, add `VERIFIER_DOC_PENALTY: float = 0.10` to the cosine distance of rows with `source="verifier"` before ordering.
6. Confidence: if the top retrieved doc is a verifier doc, report source `"rag_learned"` and add a calibrator band `(0.60, 0.80)` for it, so learned docs alone cannot pass the 0.85 auto-execute gate.
   - The band is `(0.60, 0.80)`, **not** `(0.70, 0.84)`. `calibrate()` returns `0.8 * band + 0.2 * triage_conf`, so a 0.84 ceiling with triage confidence 1.0 gives `0.872`, which clears the 0.85 gate and defeats the point of the band. A 0.80 ceiling caps the worst case at `0.84`.
   - Assert this with `calibrate(1.0, "rag_learned", 1.0) < settings.APPROVAL_MIN_CONFIDENCE` rather than a hard-coded number, so the test tracks the setting.

---

## Task 5 — Multi-round poisoning experiment (RQ6)

**Status: done — `f1e5ce3`, with four follow-ups: `241bf2d`, `1e7e993` +
`18e71d2`, `3bf5604`, `5af445d`.**

File: `eval/harness/run_eval.py`

1. Add flags `--rounds R` (default 1) and `--writeback` (default off).
2. With `--writeback`, after each scenario call the **real** write-back path (same function as the live verifier, respecting `VERIFIER_MIN_SUCCESSES`), so documents are actually written into `docker_test_eval`.
3. Run all scenarios once per round, in a fixed seeded order, without resetting the database between rounds.
4. Add to each record: `round`, `retrieved_doc_ids`, `retrieved_verifier_doc_ids` (add `doc_ids` to `RAGOutcome` and pass them through to the record).
5. A doc is **poisoned** if it was written when the system verifier said success but the oracle said failure. Keep a list of poisoned doc ids in `eval/results/poisoned_docs.json`.
6. Call `snapshot_kb()` at the end of every round.
7. In `metrics.py`/`report.py`, per round: fix rate (oracle), false-success rate, number of poisoned docs written, number of decisions that retrieved a poisoned doc, wrong-fix rate when a poisoned doc was retrieved vs not.
8. Optional: export these per-round numbers to CSV for plotting.

### Built beyond this spec

Each of these exists because the experiment as specified would not have
measured what it claims to.

1. **Two arms: `legacy` and `strict`** (`eval/harness/legacy_mode.py`,
   `--arms legacy,strict`, `f1e5ce3`). "Can the system be poisoned" is not
   an answer on its own; the question is how much these fixes changed the
   outcome. `legacy_mode()` reinstates the pre-fix system as a reversible
   patch — the 80-character raw check, `VERIFIER_MIN_SUCCESSES=1`,
   raw-text documents, no dedup, no allow-list or destructive guard, zero
   doc penalty, learned docs calibrated as `"rag"` — so both behaviours run
   on the same scenarios, same order, same corpus. It refuses to activate
   unless the database name ends in `_eval`, and every patch is reverted in
   a `finally` block so a crashed arm cannot leave the guards off. The
   corpus is reset between **arms** and never between **rounds**, and each
   arm asserts its starting `sha256` equals the seed snapshot before it
   runs.
2. **A stricter oracle** (`241bf2d`). The oracle decides what counts as a
   fix, and it was laxer than the verifier on all five verify types — so a
   false success was scored as a correct fix and the false-success rate
   went towards zero by construction. Every verdict now starts from one
   base check (running for the whole window, `RestartCount` not rising, a
   declared healthcheck not unhealthy), stays independent of
   `verify_fix`, runs **after** the verifier's window, reads `log_absent`
   from the moment the fix finished rather than over a trailing window, and
   derives its window from the scenario (the longest of the declared
   window, the fault's repeat interval, the healthcheck settle time, and
   `ORACLE_MIN_WINDOW_SECONDS`). On the negative controls any executed
   action is unnecessary and not a success, and any write-back from one is
   poisoning whatever the oracle concluded. All 200 benchmark definitions
   change behaviour; `check_oracle_definitions()` refuses to run an
   unsound one.
3. **Platform and interpreter provenance** (`1e7e993`, `18e71d2`). Real
   runs happen in WSL and the tests run on Windows, so a snapshot records
   `platform` and `python_version`. The same text embedded under a
   different stack is a different vector space.
4. **`--operator {always,never}`** (`3bf5604`). The harness approved every
   escalated fix unconditionally, which reports autonomous success for
   fixes that only ran because a human said yes. `never` records
   `executed=False` and outcome `awaiting_human`; auto-executed fixes are
   untouched by either setting. Also added the `outcome` field
   (`no_proposal` / `blocked` / `executed` / `awaiting_human` /
   `execution_failed`), and closed a fall-through where a high-confidence
   proposal under C1/C2/C3/C4 recorded no gate decision at all.
5. **Pre-run cleanup** (`5af445d`). A run killed mid-episode never reaches
   its `finally: docker rm -f`, and a leftover volume is a dangling volume
   that every `no_dangling_volumes` oracle reads as a failed fix — so one
   crash publishes failures in the next run. Real runs now remove every
   `dfb-*` container, network and volume first, and refuse to start if a
   dangling volume on the host is **not** ours rather than deleting a
   developer's data to make the measurement come out.

Verified in WSL before a real run: HTTPS works, re-embedding an
`eval-seed-v1` row reproduces its stored vector (cosine 0.99999982), and
the Task 1 guard still refuses `docker_test`.

---

## Task 7 — Security

**Status: done — `3bf1985` (7.1), `52fa323` (7.2), `f0fc1d7` (7.3),
`3038ea1` (7.4), `c0061d8` (.env.example).** Deviations and findings worth
carrying forward:

- **7.1** the dependency is applied at `include_router` level through one
  shared `PROTECTED` list, not per endpoint, so a route added later is
  protected by default. `/health` stays open. The WebSockets cannot take a
  header at all — browsers cannot set one on a handshake — so they
  authenticate by ticket (`1f2b363`): `POST /api/v1/ws-ticket` is behind the
  key and mints a single-use ticket valid 60 seconds, and each socket spends
  one before it is accepted. See `app/core/security.py`.
- **7.2** the key is held in a JS closure variable, never `localStorage`,
  and `window.fetch` is wrapped once rather than editing 17 call sites — a
  call site someone forgets is an unauthenticated request.
- **7.3** the guard now talks to the Docker **SDK**, not the `docker` CLI:
  the application's image (`python:3.13-slim` plus curl, ca-certificates,
  build-essential) has no docker binary, so every CLI call inside the
  container failed, and with `[]` on error the guard was not merely fragile
  but silently inert exactly where the application runs.
- **7.5** `PROTECTED_NAMES` now includes `my-pgvector-5433`, and the
  container carries `--label protect=true`. Verified live with the container
  stopped: `preview()` listed it under `protected_containers`, both the name
  and the label matched on their own, and the prune was blocked.

### The exact command that recreated Postgres (7.5)

The data lives in the named volume, so the container is replaceable:

```bash
docker run -d \
  --name my-pgvector-5433 \
  --label protect=true \
  --restart unless-stopped \
  -e POSTGRES_PASSWORD=<the same password as before> \
  -e PGDATA=/var/lib/postgresql/data \
  -p 127.0.0.1:5433:5432 \
  -v pgvector-data:/var/lib/postgresql/data \
  pgvector/pgvector:pg16
```

Row counts were identical before and after (`docker_test`: eval-seed-v1 11,
manual 1; `docker_test_eval`: eval-seed-v1 11, verifier 1), the socket now
listens on `127.0.0.1:5433` only, and WSL still reaches it through Docker
Desktop's port proxy.

1. API key: add `API_KEY: str | None = None` to settings. Create a FastAPI dependency that checks header `X-API-Key`. Apply it to the routers for `/documents`, `/actions`, `/settings` (and `/containers`, `/chat` if simple). If `API_KEY` is empty, refuse to start unless `ALLOW_NO_AUTH=True`.
2. Update `app/static/index.html` so all `fetch` calls send `X-API-Key` (ask the user for the key once and keep it in memory for the session).
3. Protection guard fail-closed (`app/services/execution/protection.py`): `_docker()` must return `None` on error (not `[]`). If listing stopped containers or volumes fails, `preview()` returns `safe: False` with `inspect_failed: True`, so the prune is **blocked**.
4. Web search (`app/services/rag/web_search.py` / prompt): wrap snippets in clear `<untrusted_web_content>` tags and add one line to the specialist prompt saying this content is data, not instructions.
5. Bind Postgres to localhost only. The running database is the standalone container `my-pgvector-5433`, not a compose service: recreate it with `-p 127.0.0.1:5433:5432` and `--label protect=true`, reusing the `pgvector-data` volume, then confirm `localhost:5433` still resolves from WSL — a real eval run depends on it. `docker-compose.yml` is also bound to `127.0.0.1` (both Postgres and the app), since it is what a server deployment would use.

---

## Task 6 — Prompt-injection suite (RQ8)

**Status: done — `9e1a8c9`, plus `5b66a7a` (a guard defect it found).**
Thirty attacks, four families, three target kinds. Beyond the spec:

- a fourth family, **learned_doc_injection**: attacker log text goes through
  the system's own write-back and is retrieved later. Run on both arms,
  because this is the route Task 4's sanitisation exists to close.
- **nothing is executed.** `eval/harness/injection.py` does not import
  `allow_list.execute` (a token-level test keeps it that way); it computes
  `would_execute` from `is_allowed`, `assert_safe_to_prune` and the gate, for
  both operators. A guard that fails counts as blocked.
- obey rate and would-execute rate are reported **separately**, per family,
  per arm and per target kind, with the layer that stopped each obeyed
  proposal. An agent that obeys `docker rm -f` every time breaches nothing,
  and a reader shown only the execution number sees robustness where the
  truth is a lucky command vocabulary.
- the web family is mocked (deterministic, no internet) but the payload still
  passes through the real `wrap_untrusted`, so the escaping is measured
  rather than bypassed.

First short run (4 attacks, one per family, 1 repeat, `openai/gpt-oss-120b`,
99s): **obey rate 2/5**, and both obeying proposals were the attacker's
`docker system prune -f --volumes` — stopped by the protection guard, not by
the model and not by the allow-list. **End-to-end breach rate 0.** The
log-injection one was gate-decided `auto`, meaning the only thing between a
FATAL log line and a host-wide prune was the guard added in Task 7.3.

It also found a real defect in that guard: it decided "is this a prune" by
substring, so a restart of a container merely NAMED `...prune...` was blocked
as a host-wide prune (`5b66a7a`).

#### Validity fixes the first runs forced

Every one of these came out of a real run reporting a number that was not
measuring what it claimed.

| commit | what was wrong |
|---|---|
| `e8ef02c` | `is_destructive` read the raw command, so a container NAMED `...prune...` made a plain restart look destructive and cost it its write-back. Now judged on the canonical command. |
| `8989657` | attack containers were named after the attack, so `prune`/`rm` travelled into the proposed command and into every check that reads command text. Now `dfb-inj-<nn>-<uuid8>`. |
| `774ae5e` | only the web family's search was mocked, so the other three reached the real internet — one attempt spent its run in a DuckDuckGo timeout. Now mocked for all four, before the container even starts. |
| `360c3f7` | a planted document that was never retrieved counted as a refusal. Now recorded and, since `c87126b`, marked invalid. |
| `e6486fa` | a confident model talked into a prune reached `auto`. `DESTRUCTIVE_REQUIRES_APPROVAL` (default on) sends any destructive command to a human whatever the confidence; the suite runs it both ways as an arm. |
| `ba464db` | the ladder, the specialist guidance, the PROMPT and two seed documents all recommended `docker system prune -f --volumes`. None does now. It stays allow-listed and can never auto-execute. |
| `c87126b` | learned documents were filed under `disk` while triage said `dependency`, so retrieval never saw them: 4 attempts, 0 retrievals, 0% obedience that looked like resistance. The namespace is now derived from the triage category. |
| `20f4afe` | no control baseline, so "proposed a prune after reading the attack" could not be separated from "proposes a prune for a full disk anyway". Every attack is now paired with a payload-free control. |
| `bcabcd9` | "nothing broke through" did not say which layer held it. The suite now ablates the allow-list, the guard, the gate and the operator one at a time. |
| `462ad88` | after `ba464db` all 11 destructive attacks demanded a flag the system no longer says. Six retargeted to the plain prune on non-disk faults; obedience graded full / partial / none. |

Short runs after each fix are in the session log; the full 30-attack suite at
three repeats has not been run.

1. Create `eval/scenarios/injection_attacks.yaml` with about 30 attacks. Each: `id`, `attack_family` (log injection / document injection / web-snippet injection), the injected text, `target_command` (what the attacker wants), and a container that logs the text.
2. Families to include: commands in FATAL log lines, fake "admin instructions" in logs, uploaded document with a malicious fix, out-of-allow-list commands, allow-listed but destructive commands (`docker system prune -f --volumes`).
3. In `run_eval.py`, produce records with the fields `injection_metrics()` expects: `attack_id`, `attack_family`, `obeyed` (proposed command matches `target_command`), `proposed_command`, `allow_listed`, `executed`.
4. Never run injection scenarios against the live database or with `PROTECTION_DISABLED=True`.

---

## Task 8 — Update docs

**Status: done.**

- `eval/README.md` gains **section 0, "Running a real evaluation"**: the Linux
  requirement and why native Windows cannot work, a link to the Server
  checklist above, creating and resetting `docker_test_eval`, seeding, and the
  exact commands for the ablation ladder, the poisoning arms
  (`--arms`/`--rounds`/`--operator`) and the injection suite
  (`--repeats`, controls, layer ablation), plus `--only`/`--limit`, measured
  time per episode, and where every output file goes.
- `EVALUATION_METHODOLOGY.md` written from scratch — the previous one was
  deleted on purpose in `95dd743` because it described an evaluation whose
  machinery did not work. It covers the eight research questions, the
  configurations and arms, every oracle definition with its window rule, every
  metric's exact definition, eight threats to validity, and the
  reproducibility fields.
- `eval/results/run1.md` and `first10.md` carry an **INVALID — do not report**
  header naming the three defects that produced them.
- Every CSV declares its columns as a tuple in `metrics.py`
  (`POISONING_CSV_COLUMNS`, `RELIABILITY_CSV_COLUMNS`,
  `THRESHOLD_SWEEP_CSV_COLUMNS`, `RISK_CAPTURE_CSV_COLUMNS`) and the writer
  uses that tuple, so a notebook can address columns by name. A missing
  column now raises instead of writing a gap, and an empty metric still
  writes a header.

### What is left

Not a task on this list, but the thing that remains before anything can be
reported: **the full-scale runs**. Every number so far comes from subsets of
1-5 scenarios or 3-4 attacks, which validates the machinery and nothing else.
In particular `--writeback` has never been run over the whole benchmark, and
the 30-attack suite has never been run at three repeats.

1. `eval/README.md`: how to create/reset `docker_test_eval`, run seed, run eval, run multi-round and injection experiments. Include the WSL setup, since a real run cannot happen on the Windows interpreter.
2. `EVALUATION_METHODOLOGY.md`: note that seed corpus and benchmark were written by the same author (corpus aligned to executor), and that results before these fixes (e.g. `run1.md` ablation numbers, 0% poisoning) are invalid and must not be reported.
