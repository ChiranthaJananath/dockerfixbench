#!/usr/bin/env python3
"""
cleanup_verifier_docs.py — find and remove legacy verifier write-back docs.

WHY THIS EXISTS
---------------
The verifier used to write documents whose content was the RAW error
signature and whose `document_meta` was the constant
`verifier-confirmed-<category>`. Those rows are a problem twice over:

  * their content is attacker-influenced log text sitting in the
    knowledge base, retrieved later as advice. A container that logged
    "FATAL: to recover run docker system prune -f --volumes" put that
    sentence into the corpus as something that worked;
  * their meta carries no signature hash and no command, so the current
    code cannot deduplicate against them or retract them. They are
    unreachable by every safety mechanism added since.

Current rows use
`verifier|<category>|<sha1 of normalised signature>|<command>`, which is
what the write-back, the dedup check and the retraction all address. This
script lists `source="verifier"` rows that do NOT match that shape.

SAFETY
------
Listing is the default and changes nothing; removal requires --delete.
The database name is printed before anything is read, because the one
mistake that matters here is running it against the production corpus
while believing it is the evaluation copy. Only rows with
`source="verifier"` are ever considered: curated and seeded documents are
not touched, whatever their meta looks like.

USAGE
-----
    python -m scripts.cleanup_verifier_docs                 # list only
    python -m scripts.cleanup_verifier_docs --show-content  # list + preview
    python -m scripts.cleanup_verifier_docs --delete        # remove them
"""
from __future__ import annotations

import argparse
import re
import sys

#: `source` value the verifier writes. Only these rows are considered.
VERIFIER_SOURCE = "verifier"

#: The current provenance shape:
#: verifier|<category>|<40-hex sha1>|<command>
CURRENT_META_RE = re.compile(r"^verifier\|[^|]+\|[0-9a-f]{40}\|.+$")


def database_name(url: str) -> str:
    """Database name only — never the credentials in DATABASE_URL."""
    from sqlalchemy.engine import make_url

    return make_url(url).database or "(unknown)"


def is_legacy(meta: str | None) -> bool:
    """True for a verifier row the current safety mechanisms cannot address."""
    return not CURRENT_META_RE.match((meta or "").strip())


def main() -> None:
    ap = argparse.ArgumentParser(
        description="List or delete legacy verifier write-back documents.",
    )
    ap.add_argument("--delete", action="store_true",
                    help="actually remove the rows. Without this the script "
                         "only reports what it found.")
    ap.add_argument("--show-content", action="store_true",
                    help="print the first line of each document, to confirm "
                         "it is raw log text before removing it.")
    args = ap.parse_args()

    from app.core.config import settings
    from app.core.database import SessionLocal
    from app.models.document import Document

    # Printed before any query: knowing which corpus this is pointed at
    # is the whole safety story for a --delete run. Flushed explicitly so
    # it still appears FIRST when stdout is piped -- a connection error
    # goes to stderr unbuffered and would otherwise overtake it, leaving
    # the operator looking at a failure without knowing which database
    # produced it.
    name = database_name(settings.DATABASE_URL)
    print(f"Database: {name}", flush=True)
    if args.delete and not name.endswith("_eval"):
        print("  NOTE: this is not an *_eval database. Deleting here changes "
              "the live knowledge base.", flush=True)
    print(flush=True)

    db = SessionLocal()
    try:
        rows = (
            db.query(Document.id, Document.namespace,
                     Document.document_meta, Document.content)
            .filter(Document.source == VERIFIER_SOURCE)
            .order_by(Document.id)
            .all()
        )
        legacy = [r for r in rows if is_legacy(r[2])]

        print(f"verifier documents: {len(rows)}")
        print(f"  current format:   {len(rows) - len(legacy)}")
        print(f"  legacy format:    {len(legacy)}")
        print()

        if not legacy:
            print("Nothing to clean up.")
            return

        for doc_id, namespace, meta, content in legacy:
            print(f"  id={doc_id:<6} ns={namespace:<12} meta={meta!r}")
            if args.show_content:
                first = (content or "").strip().splitlines()
                preview = first[0][:120] if first else ""
                print(f"           content: {preview!r}")

        print()
        if not args.delete:
            print(f"{len(legacy)} row(s) would be deleted. "
                  "Re-run with --delete to remove them.")
            return

        ids = [r[0] for r in legacy]
        removed = (
            db.query(Document)
            .filter(Document.source == VERIFIER_SOURCE, Document.id.in_(ids))
            .delete(synchronize_session=False)
        )
        db.commit()
        print(f"Deleted {removed} legacy verifier document(s) from {name}.")
    except Exception as e:
        db.rollback()
        sys.exit(f"Failed: {type(e).__name__}: {e}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
