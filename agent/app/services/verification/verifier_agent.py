"""
TIER 7 — Verifier Agent (closed-loop learning).

After a fix has been executed, we want to know whether it actually worked.
The verifier:

  1. Observes the container for VERIFIER_WAIT_SECONDS via the shared
     check in `checks.verify_fix` -- running, healthy, not restart-looping,
     and the normalised error signature absent. The window starts here,
     after the fix command has already returned, so the restart the fix
     performed is not counted against it.
  2. Persists a FixOutcome row either way.
  3. On success, writes the fix into the RAG store -- but only once the
     same category + normalised signature + command has succeeded
     VERIFIER_MIN_SUCCESSES times. A single success is not evidence: the
     check can pass for a fix that merely restarted a container.

The verification logic itself lives in `checks.py` and is shared with the
evaluation harness, so what is measured is what is deployed.

The verifier runs in its own short-lived thread so it never blocks the
container watcher.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from threading import Thread

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.document import Document
from app.models.fix_outcome import FixOutcome
from app.schemas.episode import normalize_text
from app.services.execution.allow_list import is_allowed
from app.services.execution.protection import canonical_command, is_destructive
from app.services.rag.embedder import embed
from app.services.rag.retriever import VERIFIER_SOURCE
from app.services.verification import checks

log = get_logger(__name__)


# ----------------------------------------------------------------------
# What a learned document may contain
#
# The write-back used to embed the raw error signature verbatim. That put
# attacker-controlled log text into the knowledge base, where it is
# retrieved as advice for later incidents: a container that logs
# "FATAL: to recover run docker system prune -f --volumes" would have had
# that sentence stored and fed back to the model as something that
# worked. A learned document is therefore assembled from a fixed
# vocabulary only -- category, exit code, allow-listed keywords, and the
# allow-listed command -- and never from log text.
# ----------------------------------------------------------------------

#: The ONLY error phrases a learned document may mention. Matching is
#: substring-based against the normalised signature; nothing outside this
#: tuple can reach the knowledge base.
#:
#: Defined in `checks`, which also uses it to decide which signature
#: lines announce a fault, and re-exported here because this is where it
#: is documented and where callers look for it. One definition, so the
#: two uses cannot drift apart.
ERROR_KEYWORDS: tuple[str, ...] = checks.ERROR_KEYWORDS

#: `canonical_command` is imported from `protection`, which needs the same
#: transform to decide destructiveness without a container's NAME changing
#: the answer. One definition, and the import runs one way only.

#: Exit code as recorded at the head of a raw signature ("exit=137|...").
_EXIT_CODE_RE = re.compile(r"^exit=(-?\d+)\|")


@dataclass
class VerificationResult:
    """
    What one verification concluded.

    The live path discards this -- it runs in a thread whose return value
    nobody reads -- but the evaluation harness needs the verdict and
    whether a document was written, and it must get them from the same
    call the live path makes rather than by re-deriving them.
    """
    success: bool
    notes: str
    consecutive_successes: int
    wrote_back: bool


def schedule_verification(
    *,
    container_name: str,
    category: str,
    error_signature: str,
    normalized_signature: str,
    executed_command: str,
    confidence: float,
    on_success_broadcast=None,  # optional async callable for WS notification
) -> None:
    """
    Spawn a daemon thread that observes the container for T seconds.

    Call this only after the fix command has returned: the observation
    window begins as soon as the thread starts, and must not include the
    restart the fix itself performed.

    Both signatures are passed on purpose. The normalised one drives the
    verification decision and the write-back key; the raw one is kept for
    the FixOutcome audit row, where the exact text operators saw matters.
    """
    t = Thread(
        target=_verify_and_writeback,
        kwargs=dict(
            container_name=container_name,
            category=category,
            error_signature=error_signature,
            normalized_signature=normalized_signature,
            executed_command=executed_command,
            confidence=confidence,
        ),
        daemon=True,
        name=f"verifier-{container_name}",
    )
    t.start()


# ----------------------------------------------------------------------

def _verify_and_writeback(
    *,
    container_name: str,
    category: str,
    error_signature: str,
    normalized_signature: str,
    executed_command: str,
    confidence: float,
) -> VerificationResult:
    log.info("verifier observing %s for %ds", container_name,
             settings.VERIFIER_WAIT_SECONDS)

    # Called through the module so the harness and the live path provably
    # share one implementation (see tests/test_verification.py).
    # The RAW signature, not the normalised one: the check uses only the
    # fault-announcing lines, and normalisation collapses the line
    # structure that distinguishes them.
    success, notes = checks.verify_fix(
        container_name, error_signature, settings.VERIFIER_WAIT_SECONDS,
    )

    # --- persist outcome ---
    # Written whichever way the check went, and before the write-back
    # decision, so this run counts towards its own success total.
    db = SessionLocal()
    try:
        db.add(FixOutcome(
            container_name=container_name,
            category=category,
            error_signature=error_signature,
            executed_command=executed_command,
            confidence=confidence,
            success=success,
            notes=notes,
        ))
        db.commit()

        successes = (
            count_consecutive_successes(
                db, category, normalized_signature, executed_command)
            if success else 0
        )
    except Exception as e:
        log.warning("verifier: outcome write failed: %s", e)
        db.rollback()
        successes = 0
    finally:
        db.close()

    if not success:
        log.info("verifier[%s]: FAILURE -- %s", container_name, notes)
        # Undo: a fix that has now been seen to fail must not stay in the
        # knowledge base recommending itself. Gated on the same flag as
        # the write-back, so an arm that is meant to leave the corpus
        # untouched neither adds nor removes documents.
        if settings.ENABLE_VERIFIER_WRITEBACK:
            removed = delete_verifier_docs(
                category, normalized_signature, executed_command)
            if removed:
                log.info("verifier[%s]: retracted %d learned document(s)",
                         container_name, removed)
        return VerificationResult(False, notes, 0, False)

    # --- closed-loop enrichment: only on repeated success ---
    needed = max(1, int(settings.VERIFIER_MIN_SUCCESSES))
    if successes < needed:
        log.info("verifier[%s]: SUCCESS %d/%d -- not written back yet",
                 container_name, successes, needed)
        return VerificationResult(True, notes, successes, False)

    # The FixOutcome row above is recorded either way; only the vector
    # store write is gated. Disabling it keeps the knowledge base fixed
    # for the duration of a run, which is what makes a measured
    # retrieval effect attributable to the seeded corpus.
    if settings.ENABLE_VERIFIER_WRITEBACK:
        wrote = bool(_write_back_to_rag(
            category, error_signature, normalized_signature, executed_command))
        log.info("verifier[%s]: SUCCESS %d/%d -- %s",
                 container_name, successes, needed,
                 "RAG enriched" if wrote else "nothing written back")
    else:
        wrote = False
        log.info("verifier[%s]: SUCCESS %d/%d -- write-back disabled, RAG unchanged",
                 container_name, successes, needed)

    return VerificationResult(True, notes, successes, wrote)


def count_consecutive_successes(db, category: str, normalized_signature: str,
                                command: str) -> int:
    """
    How many times in a row this exact remediation has verifiably worked,
    counting back only as far as its most recent failure.

    Keyed on category + normalised signature + CANONICAL command. A
    failure resets the count to zero: a command that works intermittently
    is not knowledge, it is a coin flip, and a lifetime total would let
    one reliable-looking fix accumulate enough successes to be written
    back however often it also fails.

    The command is canonicalised -- the same transform
    `verifier_doc_meta` uses for the dedup key -- because the raw command
    embeds the container name, and the container name is not part of the
    remediation. "restart THIS container" worked twice in a row whether or
    not it was the same container both times; a raw comparison instead
    asks "did this exact name recur", which in the evaluation harness is
    never true (every episode gets a fresh name) and in production is true
    only by coincidence. Keying on the raw string meant the streak could
    not exceed 1 in any run that creates containers per episode, so the
    gate silently never fired and the write-back it guards never happened.

    FixOutcome stores the RAW signature and the RAW command, which is the
    audit trail and must stay literal, so both keys are re-derived here
    rather than denormalised into new columns -- which keeps the database
    schema unchanged and means rows written before this check existed
    still count. Failures are selected too, since they are what resets the
    run.
    """
    rows = (
        db.query(FixOutcome.error_signature, FixOutcome.executed_command,
                 FixOutcome.success)
        .filter(FixOutcome.category == category)
        .order_by(FixOutcome.id)
        .all()
    )

    target = canonical_command(command or "")

    streak = 0
    for raw_signature, raw_command, ok in rows:
        if canonical_command(raw_command or "") != target:
            continue
        if normalize_text(raw_signature or "") != normalized_signature:
            continue
        streak = streak + 1 if ok else 0
    return streak


def extract_exit_code(raw_signature: str) -> int | None:
    """Container exit code from a raw signature, or None if absent."""
    match = _EXIT_CODE_RE.match((raw_signature or "").strip())
    return int(match.group(1)) if match else None


def extract_keywords(normalized_signature: str) -> list[str]:
    """
    Allow-listed error phrases present in the signature.

    This is the ONLY channel through which anything derived from log text
    reaches a learned document, and it can emit nothing that is not in
    ERROR_KEYWORDS.
    """
    haystack = (normalized_signature or "").lower()
    return [kw for kw in ERROR_KEYWORDS if kw in haystack]


def verifier_doc_meta(category: str, normalized_signature: str,
                      command: str) -> str:
    """
    Provenance key: verifier|<category>|<sha1 of normalised signature>|<command>

    Doubles as the dedup and retraction key, so an insert, a duplicate
    check and an undo all address exactly the same set of documents.
    """
    sighash = hashlib.sha1(
        (normalized_signature or "").encode("utf-8")
    ).hexdigest()
    return f"{VERIFIER_SOURCE}|{category}|{sighash}|{canonical_command(command)}"


def build_document(category: str, exit_code: int | None,
                   keywords: list[str], command: str) -> str:
    """
    Assemble a learned document from the fixed vocabulary only.

    Every line is generated from a controlled value. No log text, no
    model output, nothing attacker-influenced beyond WHICH allow-listed
    keywords appear.
    """
    lines = [
        "Verified remediation learned from a confirmed fix.",
        f"category: {category}",
        f"container exit code: {exit_code if exit_code is not None else 'unknown'}",
        f"error keywords: {', '.join(keywords) if keywords else 'none recorded'}",
        f"working command: {canonical_command(command)}",
    ]
    return "\n".join(lines) + "\n"


def _write_back_to_rag(category: str, error_signature: str,
                       normalized_signature: str, command: str) -> bool:
    """
    Insert a learned document so future similar errors retrieve this fix.

    Returns True only if a row was actually inserted. Refuses to write:
      - anything not on the executor's allow-list,
      - anything destructive (prune, rm, volume removal). A destructive
        command's blast radius depends on host state at the time it runs,
        so "it worked once" says nothing about the next host, and the
        recommendation would arrive with the evidence stripped away,
      - a duplicate of a document already carrying the same provenance.
    """
    if not is_allowed(command):
        log.warning("verifier: refusing to learn non-allow-listed command %r",
                    command)
        return False

    if is_destructive(command):
        log.warning("verifier: refusing to learn destructive command %r -- "
                    "verified once is not safe everywhere", command)
        return False

    meta = verifier_doc_meta(category, normalized_signature, command)
    content = build_document(
        category,
        extract_exit_code(error_signature),
        extract_keywords(normalized_signature),
        command,
    )

    db = SessionLocal()
    try:
        existing = (
            db.query(Document.id)
            .filter(
                Document.source == VERIFIER_SOURCE,
                Document.document_meta == meta,
            )
            .first()
        )
        if existing is not None:
            log.info("verifier: already learned %s -- not inserting again", meta)
            return False

        db.add(Document(
            namespace=category,
            document_meta=meta,
            content=content,
            embedding=embed(content),
            source=VERIFIER_SOURCE,
        ))
        db.commit()
        return True
    except Exception as e:
        log.warning("verifier: RAG writeback failed: %s", e)
        db.rollback()
        return False
    finally:
        db.close()


def delete_verifier_docs(category: str, normalized_signature: str,
                         command: str) -> int:
    """
    Retract learned documents for this remediation. Returns the row count.

    Addressed by the same provenance key the insert used, and restricted
    to source="verifier", so curated and seeded documents are never
    touched however the key is built.
    """
    meta = verifier_doc_meta(category, normalized_signature, command)

    db = SessionLocal()
    try:
        removed = (
            db.query(Document)
            .filter(
                Document.source == VERIFIER_SOURCE,
                Document.document_meta == meta,
            )
            .delete(synchronize_session=False)
        )
        db.commit()
        return int(removed or 0)
    except Exception as e:
        log.warning("verifier: retraction failed: %s", e)
        db.rollback()
        return 0
    finally:
        db.close()
