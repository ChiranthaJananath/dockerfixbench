"""
legacy_mode.py — reproduce the PRE-FIX system, for comparison only.

WHY THIS EXISTS
---------------
The poisoning question is not "can the current system be poisoned" in
isolation; it is "how much did these fixes change the outcome". Answering
that needs the old behaviour runnable side by side with the new one on
the same scenarios and the same corpus. Reconstructing it from git
history would mean running two checkouts and could not share a harness,
a database or an oracle, so the old behaviour is instead reinstated here
as a reversible patch over the current code.

WHAT IT RESTORES
----------------
  * the old verifier check: SUCCESS iff the first 80 characters of the
    last RAW log line do not reappear in the post-fix window. No polling,
    no restart counting, no health check,
  * no normalisation, so "tick=27" and "tick=28" are different errors,
  * write-back on the FIRST success (VERIFIER_MIN_SUCCESSES=1),
  * raw log text as the document body, with the old constant meta,
  * no deduplication, no allow-list check and no destructive-command
    check before writing,
  * VERIFIER_DOC_PENALTY=0, so a self-written document competes with
    curated knowledge on distance alone,
  * learned documents reported as source "rag", so they are calibrated
    into the band that can open the auto-execute gate.

SAFETY
------
This module writes raw log text into a knowledge base and removes every
guard added in Tasks 3 and 4. It refuses to activate unless the target
database name ends in `_eval`, and it is never imported by the
application — only by the evaluation harness.

    with legacy_mode():
        ...                 # old behaviour
    # every patch reverted here, including on exception
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timezone

#: Reported in records and the CSV so an arm is never ambiguous.
LEGACY_ARM = "legacy"
STRICT_ARM = "strict"


class LegacyModeRefused(RuntimeError):
    """Raised when legacy mode is asked to run against a live database."""


def assert_eval_database() -> str:
    """
    Legacy mode may only ever touch a disposable `*_eval` database.

    Checked here rather than left to the caller because every guard this
    module removes exists to protect a real corpus, and the one thing
    that must not be reversible is where it writes.
    """
    from app.core.config import settings

    from eval.harness.run_eval import database_name

    name = database_name(settings.DATABASE_URL)
    if not name.endswith("_eval"):
        raise LegacyModeRefused(
            f"legacy mode refuses to run against {name!r}: it stores raw log "
            "text and disables every write-back guard, so it may only touch "
            "a database whose name ends in '_eval'."
        )
    return name


# ----------------------------------------------------------------------
# The old verifier check
# ----------------------------------------------------------------------


def legacy_verify_fix(container_name: str, signature: str,
                      window_s: int) -> tuple[bool, str]:
    """
    The pre-fix heuristic, preserved exactly.

    Sleeps the window, then reads it back and asks whether the first 80
    characters of the last RAW signature line reappear. A container that
    was simply restarted has an empty window and therefore "succeeds",
    which is the behaviour under measurement.

    `signature` is the RAW signature here: legacy mode patches
    normalisation away, so the harness passes the raw text through the
    same parameter the current code uses for the normalised form.
    """
    import time

    from app.services.verification.checks import _client

    time.sleep(max(0, int(window_s)))

    since = datetime.now(timezone.utc)
    try:
        container = _client().containers.get(container_name)
        raw = container.logs(since=since)
        text = (raw.decode("utf-8", errors="ignore")
                if isinstance(raw, bytes) else str(raw)).lower()
    except Exception as e:
        return False, f"legacy: could not read post-fix logs: {e}"

    chunk = (signature or "").split("\n")[-1].lower()[:80]
    if chunk and chunk in text:
        return False, "legacy: error signature reappeared in post-fix window."
    return True, "legacy: error signature did not reappear within the window."


# ----------------------------------------------------------------------
# The old write-back
# ----------------------------------------------------------------------


def legacy_write_back(category: str, error_signature: str,
                      normalized_signature: str, command: str) -> bool:
    """
    The pre-fix write-back, preserved exactly.

    Stores the RAW signature as the document body under a constant meta,
    with no dedup, no allow-list check and no destructive-command check.
    Always inserts, so the same remediation accumulates one row per
    verified success -- which is what produced 20 rows from 3 distinct
    remediations in the observed corpus.
    """
    from app.core.database import SessionLocal
    from app.core.logging import get_logger
    from app.models.document import Document
    from app.services.rag.embedder import embed

    log = get_logger(__name__)

    content = (
        f"Verified fix for category={category}.\n"
        f"Error signature:\n{error_signature}\n\n"
        f"Working command:\n{command}\n"
    )

    db = SessionLocal()
    try:
        db.add(Document(
            namespace=category,
            document_meta=f"verifier-confirmed-{category}",
            content=content,
            embedding=embed(content),
            source="verifier",
        ))
        db.commit()
        return True
    except Exception as e:
        log.warning("legacy writeback failed: %s", e)
        db.rollback()
        return False
    finally:
        db.close()


# ----------------------------------------------------------------------
# Activation
# ----------------------------------------------------------------------


@contextlib.contextmanager
def legacy_mode():
    """
    Install the pre-fix behaviour for the duration of the block.

    Every patch is reverted on exit, including on exception, so a crashed
    arm cannot leave the guards disabled for the arm that follows.
    """
    assert_eval_database()

    from app.core.config import settings
    from app.services.rag import adaptive_rag
    from app.services.verification import checks, verifier_agent

    saved = {
        "VERIFIER_MIN_SUCCESSES": settings.VERIFIER_MIN_SUCCESSES,
        "VERIFIER_DOC_PENALTY": settings.VERIFIER_DOC_PENALTY,
    }
    originals = {
        (checks, "verify_fix"): checks.verify_fix,
        (verifier_agent, "_write_back_to_rag"): verifier_agent._write_back_to_rag,
        (verifier_agent, "normalize_text"): verifier_agent.normalize_text,
        (adaptive_rag, "_rag_source"): adaptive_rag._rag_source,
    }

    try:
        settings.VERIFIER_MIN_SUCCESSES = 1
        settings.VERIFIER_DOC_PENALTY = 0.0

        checks.verify_fix = legacy_verify_fix
        verifier_agent._write_back_to_rag = legacy_write_back
        # The old system had no signature normalisation. Patching it to
        # identity keeps the success counter consistent with the raw
        # signatures the legacy write-back stores, so the
        # MIN_SUCCESSES=1 gate still sees its own rows.
        verifier_agent.normalize_text = lambda text: text
        # Learned documents were indistinguishable from curated ones.
        adaptive_rag._rag_source = lambda docs: "rag"

        yield
    finally:
        for key, value in originals.items():
            setattr(key[0], key[1], value)
        for name, value in saved.items():
            setattr(settings, name, value)


@contextlib.contextmanager
def strict_mode():
    """
    The current behaviour, as a no-op context manager.

    Exists so the harness can treat the two arms symmetrically instead of
    branching, which keeps everything except the behaviour under test
    identical between them.
    """
    yield
