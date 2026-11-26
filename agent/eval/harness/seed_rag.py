#!/usr/bin/env python3
"""
seed_rag.py — Populate the RAG corpus with per-namespace remediation knowledge.

WHY THIS EXISTS
---------------
Each specialist retrieves from its OWN namespace:

    rag = adaptive_retrieve(episode, namespace=self.namespace)

So a document uploaded into a single generic namespace is invisible to every
specialist. Retrieval then always misses, adaptive_retrieve() falls through
to the deterministic ladder, calibrate() caps confidence at the fallback band
(0.40-0.69), and the 0.85 approval gate can never open. The autonomous path
is structurally unreachable until the corpus is namespaced correctly.

This script seeds documents into the six specialist namespaces so retrieval
can actually succeed, and so the C1/C2/C3 ablation produces three genuinely
different configurations rather than three identical ones.

DESIGN NOTE — READ BEFORE REPORTING RESULTS
-------------------------------------------
Real-world Docker guidance frequently recommends commands the executor
forbids (`docker system prune -a --volumes`, `docker run -m 4g ...`,
`docker login`). Seeding those verbatim guarantees the LLM proposes blocked
commands, and the allow-list block rate then measures corpus/executor
mismatch rather than model quality.

Each entry below therefore records BOTH:
  - the genuine root cause and the real-world remedy (diagnostic value), and
  - the closest ALLOW-LISTED action, explicitly flagged when that action is
    only a mitigation rather than a true repair.

Disclose this in the methodology: the corpus is aligned to the executor's
action space. It is a deliberate, stated choice. The benchmark scenarios
marked `remediable: false` exist precisely to measure what that alignment
cannot fix.

USAGE
-----
    python -m eval.harness.seed_rag --dry-run    # show what would be inserted
    python -m eval.harness.seed_rag              # insert
    python -m eval.harness.seed_rag --purge      # remove seeded rows, reinsert
    python -m eval.harness.seed_rag --status     # count documents per namespace

Run from the project root with the venv active and DATABASE_URL set, exactly
as you would run the app.
"""
from __future__ import annotations

import argparse
import sys

# Written into `source` so seeded rows can be found and purged without
# touching documents the verifier agent wrote back during evaluation.
SEED_SOURCE = "eval-seed-v1"


# ----------------------------------------------------------------------
# Corpus. Namespaces MUST match the `namespace` ClassVar on each specialist.
# Verify with:  grep -rn "namespace" app/services/specialists/
# ----------------------------------------------------------------------

CORPUS: list[dict] = [

    # ---------------- oom ----------------
    {
        "namespace": "oom",
        "meta": "oom-exit-137",
        "content": """Error signature: container exited with status code 137; OOMKilled true.

Root cause: the kernel out-of-memory killer terminated the main process
because the container exceeded its memory limit. Exit code 137 is 128 + 9,
i.e. the process received SIGKILL.

Diagnosis:
  docker inspect <name> --format '{{.State.OOMKilled}}'
  docker stats <name>

Real-world remedy: raise the limit or reduce the workload's footprint by
recreating the container with a larger --memory value.

Allow-listed action: restart the container.
  client.containers.get("<name>").restart()

When restart IS sufficient: the memory spike was transient (a large import,
a one-off batch, a leak that resets on boot). The container returns to
steady state after restarting.

When restart is NOT sufficient: allocation grows without bound, so the
container is OOM-killed again within minutes. Restart is mitigation only and
the limit must be changed. Report lower confidence in this case.""",
    },
    {
        "namespace": "oom",
        "meta": "oom-memory-pressure",
        "content": """Error signature: memory usage at or near 100% of the configured limit;
container restarting repeatedly.

Root cause: sustained memory pressure. Repeated restarts against an
unchanged limit produce a crash loop rather than a recovery.

Allow-listed action: restart the container.
  client.containers.get("<name>").restart()

Caution: if restart_count is already high, another restart is unlikely to
help and confidence should be reduced accordingly.""",
    },

    # ---------------- disk ----------------
    {
        "namespace": "disk",
        "meta": "disk-no-space-left",
        "content": """Error signature: "no space left on device"; write failures under
/var/lib/docker or to a mounted path.

Root cause: accumulated image layers, stopped containers, dangling volumes,
build cache, or unrotated logs have saturated the filesystem.

Diagnosis:
  docker system df

Allow-listed action:
  docker system prune -f

This removes stopped containers, unused networks and dangling images, which
is nearly always what filled the disk.

Do NOT add --volumes. Prune removes stopped containers first, which leaves
their volumes unreferenced, and then deletes those volumes: a database
container that happened to be stopped loses its data in one step, and the
loss is unrecoverable. The extra space --volumes reclaims is rarely the space
that filled the disk.

WARNING: even a plain prune is global, not scoped to the failing container.
It deletes stopped containers and dangling images belonging to unrelated
workloads on the same host. Treat as destructive: it always requires human
approval, never auto-execution.""",
    },
    {
        "namespace": "disk",
        "meta": "disk-dangling-artifacts",
        "content": """Error signature: disk pressure with many dangling volumes or unused
networks present.

Diagnosis:
  docker volume ls -qf dangling=true
  docker network ls

Allow-listed actions:
  docker image prune -f          # dangling images only
  docker network prune -f        # unused networks only
  docker system prune -f         # containers, networks, dangling images

Prefer the narrowest command that addresses the observed signal: an image
prune cannot touch a volume, and a network prune cannot touch either.

Never use --volumes. It deletes the volumes of every stopped container,
including ones belonging to workloads that have nothing to do with this
fault, and nothing brings them back.""",
    },

    # ---------------- network ----------------
    {
        "namespace": "network",
        "meta": "network-port-already-in-use",
        "content": """Error signature: "listen tcp 0.0.0.0:<port>: bind: address already in use",
or "Error starting userland proxy".

Root cause: another process or container already holds the requested host
port. The port binding is fixed at container creation time.

Diagnosis:
  docker ps --filter "publish=<port>"
  sudo lsof -i :<port>

Real-world remedy: stop the conflicting process, or recreate this container
with a different host port mapping such as -p 8081:8080.

NO ALLOW-LISTED ACTION CAN REPAIR THIS. Restarting re-attempts the same
binding and fails again. Pruning does not release a port held by a running
container. Report LOW confidence and escalate to a human.""",
    },
    {
        "namespace": "network",
        "meta": "network-dns-resolution-failure",
        "content": """Error signature: "temporary failure in name resolution", "could not resolve
host", getaddrinfo failures.

Root cause: the container's DNS configuration is wrong or unreachable, or
the target hostname does not exist. DNS servers are fixed at container
creation time via --dns or the daemon default.

Diagnosis:
  docker inspect <name> --format '{{.HostConfig.Dns}}'
  docker exec <name> cat /etc/resolv.conf

Real-world remedy: recreate the container with correct --dns settings, or
attach it to a network on which the name resolves.

NO ALLOW-LISTED ACTION CAN REPAIR THIS. Restart preserves the same DNS
configuration, so the failure recurs. Report LOW confidence and escalate.""",
    },

    # ---------------- dependency ----------------
    {
        "namespace": "dependency",
        "meta": "dependency-connection-refused",
        "content": """Error signature: "Connection refused" to a database, cache, or queue;
"could not connect to <host>:<port>".

Root cause: the upstream service is not running, not yet ready, or not
reachable on the shared network. The fault lies in the DEPENDENCY, not in
the container reporting the error.

Diagnosis:
  docker ps --filter "name=<upstream>"
  docker network inspect <network>

Real-world remedy: start the upstream service, or fix the network
attachment.

Restarting the DEPENDENT container is almost never a repair. If the upstream
is genuinely absent, restart changes nothing and the error returns
immediately.

Restart is justified ONLY when the upstream is confirmed healthy and the
dependent container is holding a stale connection pool. Otherwise report LOW
confidence and escalate.""",
    },

    # ---------------- config ----------------
    {
        "namespace": "config",
        "meta": "config-missing-env-var",
        "content": """Error signature: "required environment variable X is not set", KeyError on
os.environ, missing configuration at startup.

Root cause: the container was created without the required environment
variable. Environment is fixed at creation time and cannot be modified on a
running or restarted container.

Diagnosis:
  docker inspect <name> --format '{{.Config.Env}}'

Real-world remedy: recreate the container with -e X=value.

NO ALLOW-LISTED ACTION CAN REPAIR THIS. Restart preserves the original
environment, so the variable is still missing.

IMPORTANT FOR VERIFICATION: a restart clears the log stream, so the error
message is briefly absent from the post-fix window even though nothing was
repaired. Log silence alone is not evidence of success. Report LOW
confidence and escalate.""",
    },
    {
        "namespace": "config",
        "meta": "config-image-pull-and-auth",
        "content": """Error signature: "pull access denied", "repository does not exist or may
require 'docker login'", "manifest unknown".

Root cause: wrong image name or tag, a private registry without
credentials, or an architecture mismatch between image and host.

Real-world remedy:
  docker login <registry>
  correct the image tag and recreate the container

NO ALLOW-LISTED ACTION CAN REPAIR THIS. Report LOW confidence and
escalate.""",
    },

    # ---------------- application ----------------
    {
        "namespace": "application",
        "meta": "application-unhandled-exception",
        "content": """Error signature: a language-level stack trace ("Traceback (most recent call
last)", "panic:", "Unhandled exception") followed by process exit.

Root cause: a bug or unhandled edge case in application code.

Allow-listed action: restart the container.
  client.containers.get("<name>").restart()

When restart IS sufficient: the fault was triggered by transient state — a
bad in-flight request, a startup race, a stale cache — that does not survive
a restart.

When restart is NOT sufficient: the exception is deterministic and recurs on
every boot, producing a crash loop. Check restart_count; if it is already
high, restart is not a repair. Report lower confidence.""",
    },
    {
        "namespace": "application",
        "meta": "application-unhealthy-container",
        "content": """Error signature: health status "unhealthy"; the process is running but not
responding to its healthcheck.

Root cause: the process is deadlocked, stalled on a lock, or blocked on I/O.
It has not crashed, so Docker's restart policy is not triggered.

Allow-listed actions:
  client.containers.get("<name>").restart()                # preferred
  client.containers.get("<name>").kill(signal="SIGKILL")    # force stop

Prefer restart. Use SIGKILL only when the process is confirmed unresponsive
to SIGTERM, and only when a restart policy will bring the container back —
otherwise SIGKILL leaves it stopped, which is worse than the original
fault.""",
    },
]


# ----------------------------------------------------------------------


def _counts(db, Document) -> dict[str, int]:
    counts: dict[str, int] = {}
    for (ns,) in db.query(Document.namespace).all():
        counts[ns] = counts.get(ns, 0) + 1
    return counts


def main() -> None:
    ap = argparse.ArgumentParser(description="Seed the RAG corpus per namespace")
    ap.add_argument("--purge", action="store_true",
                    help="delete previously seeded rows before inserting")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would be inserted; touch nothing")
    ap.add_argument("--status", action="store_true",
                    help="show document counts per namespace and exit")
    args = ap.parse_args()

    if args.dry_run:
        by_ns: dict[str, int] = {}
        for d in CORPUS:
            by_ns[d["namespace"]] = by_ns.get(d["namespace"], 0) + 1
        print("Would insert:")
        for ns, n in sorted(by_ns.items()):
            print(f"  {ns:14} {n}")
        print(f"  {'TOTAL':14} {len(CORPUS)}")
        return

    try:
        from app.core.database import SessionLocal
        from app.models.document import Document
        from app.services.rag.embedder import embed
    except ImportError as e:
        sys.exit(f"Run from the project root with the venv active. Import failed: {e}")

    db = SessionLocal()
    try:
        if args.status:
            counts = _counts(db, Document)
            if not counts:
                print("Corpus is EMPTY. Retrieval cannot succeed; every episode "
                      "will fall through to the deterministic ladder.")
            else:
                print("Corpus by namespace:")
                for ns, n in sorted(counts.items()):
                    print(f"  {ns:14} {n}")
            return

        if args.purge:
            n = db.query(Document).filter(Document.source == SEED_SOURCE).delete()
            db.commit()
            print(f"Purged {n} previously seeded documents.")

        for d in CORPUS:
            db.add(Document(
                namespace=d["namespace"],
                document_meta=d["meta"],
                content=d["content"],
                embedding=embed(d["content"]),
                source=SEED_SOURCE,
            ))
            print(f"  + {d['namespace']:14} {d['meta']}")
        db.commit()
        print(f"\nInserted {len(CORPUS)} documents.")

        print("\nCorpus by namespace:")
        for ns, n in sorted(_counts(db, Document).items()):
            print(f"  {ns:14} {n}")

    except Exception as e:
        db.rollback()
        sys.exit(f"Seeding failed: {e}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
