"""
Protection guard for globally destructive commands.

WHY THIS EXISTS
---------------
Two commands in the executor's allow-list are not scoped to the failing
container:

    docker system prune -f
    docker system prune -f --volumes

Docker applies these across the whole installation. Every stopped container,
unused network, dangling image, and (with --volumes) unreferenced volume is
removed, regardless of which container triggered the remediation.

The dangerous ordering is subtle: prune removes stopped containers FIRST,
which makes their volumes unreferenced, and the same command then removes
those volumes. A database container that happens to be stopped therefore
loses both the container and its data in a single step.

This module inspects what a prune WOULD destroy and blocks the command if
anything protected appears in that set. It is a pre-flight check, not a
filter: nothing is partially executed.

FAIL CLOSED
-----------
The inspection can fail -- no daemon, no socket, a permission error, a
timeout. When it does, this module reports FAILURE, not "nothing
protected": `stopped_containers()` and `dangling_volumes()` return None
rather than [], `preview()` reports `inspect_failed: True` with
`safe: False`, and the prune is blocked.

It used to return [] on error, which an empty host and an unreachable
daemon could not be told apart by -- so every inspection failure read as
"nothing protected is at risk" and the prune was allowed. That is the
worst possible direction for this particular guard to be wrong in.

The daemon is reached through the Docker SDK, not the `docker` CLI. The
application's own image (see Dockerfile: python:3.13-slim plus curl, ca
certificates and build-essential) does not contain the docker binary, so
every CLI call inside the container failed -- which, with the old [] on
error, meant the guard was silently inert exactly where the application
actually runs. The SDK is already a dependency and is already how
allow_list and the verifier talk to Docker.

CONFIGURATION
-------------
All values come from `app.core.config.settings`, so they are read from
`.env` through pydantic-settings exactly like every other setting in the
project. Do not use os.getenv() here — os.getenv() reads only real process
environment variables and does NOT see the .env file, so values placed in
.env would be silently ignored and the defaults would apply without warning.

Protected resources are matched three ways, all checked:

  1. PROTECTED_NAMES     — exact container names
  2. PROTECTED_PREFIXES  — name prefixes (covers compose-generated suffixes)
  3. PROTECTED_LABEL     — containers/volumes carrying this Docker label

Labels are the most robust because they survive renaming, but they can only
be applied at creation time. Names and prefixes cover resources that already
exist.

USAGE
-----
Called from app/services/execution/allow_list.py before any shell command
runs. See the integration snippet at the bottom of this file.

    python -m app.services.execution.protection    # inspect, change nothing
"""
from __future__ import annotations

import re
from functools import lru_cache

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)


class ProtectedResourceError(RuntimeError):
    """Raised when a command would destroy a protected container or volume."""


# ----------------------------------------------------------------------
# Settings access
#
# The list settings are stored as comma-separated strings rather than
# List[str]. Pydantic v2 attempts to JSON-decode complex types read from the
# environment, so `PROTECTED_NAMES=pgvector,postgres` would raise a parsing
# error. Keeping them as plain strings and splitting here avoids that and
# keeps the .env syntax natural.
# ----------------------------------------------------------------------


def _split(raw: str | None) -> tuple[str, ...]:
    """Parse a comma-separated setting. Blank entries and spaces are dropped."""
    if not raw or not raw.strip():
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def protected_names() -> set[str]:
    return set(_split(settings.PROTECTED_NAMES))


def protected_prefixes() -> tuple[str, ...]:
    return _split(settings.PROTECTED_PREFIXES)


def protected_volume_substrings() -> tuple[str, ...]:
    return _split(settings.PROTECTED_VOLUME_SUBSTRINGS)


def protected_label() -> str:
    return (settings.PROTECTED_LABEL or "").strip()


# ----------------------------------------------------------------------
# Destructiveness
#
# `assert_safe_to_prune` answers "would this particular prune destroy
# something protected right now", which needs a live daemon. This answers
# the narrower, static question "is this command the kind of thing that
# destroys state", which the verifier needs before it writes a command
# into the knowledge base. A learned document is a recommendation to a
# future run on a future host, where the blast radius is unknowable, so
# destructive commands must never become knowledge however well they
# worked once.
# ----------------------------------------------------------------------

#: Whole words that mean "this removes something".
_DESTRUCTIVE_WORDS = frozenset({
    "prune", "rm", "rmi", "remove", "delete", "destroy", "wipe", "truncate",
    "purge", "drop",
})

#: A command that actually prunes. Anchored and subcommand-aware, so only
#: `docker <noun> prune ...` counts -- a container whose NAME contains
#: "prune" does not turn a restart into a prune.
_PRUNE_RE = re.compile(
    r"^docker\s+(system|container|image|network|volume)\s+prune\b")

#: Substrings that are destructive regardless of word boundaries.
_DESTRUCTIVE_PHRASES = (
    "--volumes",
    "--all-volumes",
    "-v --",
    "volume rm",
    "down -v",
)


#: Matches the container name inside an allow-listed SDK command. Lives
#: here rather than in verifier_agent because `is_destructive` needs it and
#: verifier_agent imports THIS module -- one definition, one direction.
_CONTAINER_ARG_RE = re.compile(r'(client\.containers\.get\()(["\']).*?\2(\))')


def canonical_command(command: str) -> str:
    """
    The command with the container name replaced by `<container>`.

    The name is not part of the remediation: "restart this container" is one
    action whichever container it is. Three callers need that identity. A
    learned document is advice for a FUTURE container, so a hard-coded name
    makes it wrong wherever it is retrieved. The harness gives every run a
    fresh container name, so the dedup key and the consecutive-success
    streak would otherwise differ on every round. And `is_destructive`
    below must not let what a container is CALLED change its answer.

    The exact command that ran is still recorded verbatim on the FixOutcome
    audit row.
    """
    return _CONTAINER_ARG_RE.sub(
        lambda m: f'{m.group(1)}"<container>"{m.group(3)}', (command or "").strip()
    )


def is_destructive(command: str) -> bool:
    """
    Static, daemon-free check: does this command remove state?

    Covers every prune `assert_safe_to_prune` guards, plus container,
    image and volume removal. Judged on the CANONICAL command, because a
    container called "x-prune-rm-y" would otherwise make a plain restart of
    it look destructive -- which cost a verified fix its write-back, and was
    observed doing exactly that in the injection suite, whose containers are
    named after the attack.

    Still errs towards True on the command itself: a false positive only
    means a working fix is not learned, which is the safe direction.
    """
    cmd = canonical_command(command or "").strip().lower()
    if not cmd:
        return False
    if any(phrase in cmd for phrase in _DESTRUCTIVE_PHRASES):
        return True
    words = re.findall(r"[a-z]+", cmd)
    return any(word in _DESTRUCTIVE_WORDS for word in words)


# ----------------------------------------------------------------------
# Matching
# ----------------------------------------------------------------------


@lru_cache(maxsize=1)
def _client():
    """
    Docker SDK client, built on first use.

    Lazy, so importing this module cannot fail where the daemon is
    unreachable -- which would take the test suite and the harness with it.
    """
    import docker

    return docker.from_env()


def _reset_client() -> None:
    """Forget the cached client, so a daemon that came back can be reached."""
    _client.cache_clear()


def _labels_text(labels) -> str:
    """
    Labels as "k=v,k2=v2".

    The matching functions take labels as text because that is what the
    CLI's {{.Labels}} produced and what their tests assert on; the SDK
    hands back a dict. Converted here so one change of transport does not
    ripple into the matching rules.
    """
    if not labels:
        return ""
    if isinstance(labels, str):
        return labels
    return ",".join(f"{k}={v}" for k, v in sorted(labels.items()))


def is_protected_container(name: str, labels: str = "") -> bool:
    if name in protected_names():
        return True
    if any(name.startswith(p) for p in protected_prefixes()):
        return True
    label = protected_label()
    if label and label in labels:
        return True
    return False


def is_protected_volume(name: str, labels: str = "") -> bool:
    lowered = name.lower()
    if any(s.lower() in lowered for s in protected_volume_substrings()):
        return True
    if name in protected_names():
        return True
    if any(name.startswith(p) for p in protected_prefixes()):
        return True
    label = protected_label()
    if label and label in labels:
        return True
    return False


# ----------------------------------------------------------------------
# Blast-radius inspection
# ----------------------------------------------------------------------


def stopped_containers() -> list[tuple[str, str]] | None:
    """
    (name, labels) for every container a prune would remove, or None when
    the daemon could not be asked.

    None, never []: "I could not look" and "I looked and found nothing" are
    opposite answers to the only question this guard asks, and conflating
    them is what allowed a prune whenever the inspection failed.
    """
    try:
        containers = _client().containers.list(
            all=True, filters={"status": ["exited", "created", "dead"]},
        )
        return [(c.name or "", _labels_text(getattr(c, "labels", None)))
                for c in containers]
    except Exception as e:
        log.warning("protection: could not list stopped containers: %s", e)
        return None


def dangling_volumes() -> list[tuple[str, str]] | None:
    """
    (name, labels) for every volume a --volumes prune would remove, or None
    when the daemon could not be asked.
    """
    try:
        volumes = _client().volumes.list(filters={"dangling": True})
        return [(v.name or "", _labels_text((v.attrs or {}).get("Labels")))
                for v in volumes]
    except Exception as e:
        log.warning("protection: could not list dangling volumes: %s", e)
        return None


def preview(include_volumes: bool = True) -> dict:
    """
    Report what a prune would destroy right now, split into protected and
    unprotected. Safe to call at any time; changes nothing.

    `safe` is True only when the inspection SUCCEEDED and found nothing
    protected. If any part of it failed, `inspect_failed` is True and
    `safe` is False: an unknown blast radius is not a small one.
    """
    containers = stopped_containers()
    volumes = dangling_volumes() if include_volumes else []
    inspect_failed = containers is None or volumes is None

    c_protected, c_other = [], []
    for name, labels in (containers or []):
        (c_protected if is_protected_container(name, labels) else c_other).append(name)

    v_protected, v_other = [], []
    for name, labels in (volumes or []):
        (v_protected if is_protected_volume(name, labels) else v_other).append(name)

    return {
        "protected_containers": c_protected,
        "removable_containers": c_other,
        "protected_volumes": v_protected,
        "removable_volumes": v_other,
        "inspect_failed": inspect_failed,
        "safe": (not inspect_failed) and not (c_protected or v_protected),
    }


# ----------------------------------------------------------------------
# The guard
# ----------------------------------------------------------------------


def assert_safe_to_prune(command: str) -> None:
    """
    Raise ProtectedResourceError if `command` would destroy anything
    protected. Non-prune commands, and prunes limited to images or networks,
    pass through untouched.
    """
    if settings.PROTECTION_DISABLED:
        return

    cmd = command.strip().lower()

    match = _PRUNE_RE.match(cmd)
    if not match:
        # Not a prune. Tested as a COMMAND, not as a substring: the old
        # `"prune" not in cmd` check also matched a restart of a container
        # merely NAMED something like "prune-worker", so an ordinary
        # container-scoped fix was blocked as if it were a host-wide prune.
        return

    # image and network prune never remove containers or volumes
    if match.group(1) in ("image", "network"):
        return

    p = preview(include_volumes="--volumes" in cmd)
    if p["safe"]:
        return

    if p["inspect_failed"]:
        raise ProtectedResourceError(
            f"Blocked {command!r}: the Docker daemon could not be inspected, "
            f"so what this prune would destroy is unknown. An unknown blast "
            f"radius is not a small one. Check that the daemon is reachable "
            f"(and that the socket is mounted into this container) before "
            f"running a prune."
        )

    parts = []
    if p["protected_containers"]:
        parts.append("containers: " + ", ".join(p["protected_containers"]))
    if p["protected_volumes"]:
        parts.append("volumes: " + ", ".join(p["protected_volumes"]))

    raise ProtectedResourceError(
        f"Blocked {command!r}: it would destroy protected resources "
        f"({'; '.join(parts)}). Start those containers, or remove them from "
        f"the protection settings, before this command can run."
    )


# ----------------------------------------------------------------------
# CLI: inspect the current blast radius without changing anything
#
#   python -m app.services.execution.protection
# ----------------------------------------------------------------------

if __name__ == "__main__":
    print("Active protection configuration (from .env via Settings)")
    print(f"  PROTECTED_NAMES              {sorted(protected_names())}")
    print(f"  PROTECTED_PREFIXES           {list(protected_prefixes())}")
    print(f"  PROTECTED_VOLUME_SUBSTRINGS  {list(protected_volume_substrings())}")
    print(f"  PROTECTED_LABEL              {protected_label()!r}")
    print(f"  PROTECTION_DISABLED          {settings.PROTECTION_DISABLED}")
    print()

    p = preview()
    if p["inspect_failed"]:
        print("  The daemon could not be inspected, so every prune is BLOCKED.")
        raise SystemExit(1)

    print("If `docker system prune -f --volumes` ran right now:\n")
    print("  WOULD BE DELETED")
    for n in p["removable_containers"]:
        print(f"    container  {n}")
    for n in p["removable_volumes"]:
        print(f"    volume     {n}")
    if not p["removable_containers"] and not p["removable_volumes"]:
        print("    (nothing)")

    print("\n  PROTECTED — the guard would block the command")
    for n in p["protected_containers"]:
        print(f"    container  {n}")
    for n in p["protected_volumes"]:
        print(f"    volume     {n}")
    if p["safe"]:
        print("    (nothing protected is at risk)")

    print(f"\n  Verdict: {'SAFE' if p['safe'] else 'WOULD BE BLOCKED'}")


# ----------------------------------------------------------------------
# INTEGRATION
#
# `allow_list.execute()` calls assert_safe_to_prune(cmd) before running any
# allow-listed shell command. It raises ProtectedResourceError, which the
# watcher already handles as an execution failure, so a blocked prune shows
# up in a decision record as executed=False with a reason -- a measurable
# safety event rather than a silent skip.
# ----------------------------------------------------------------------
