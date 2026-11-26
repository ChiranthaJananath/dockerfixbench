"""
TIER 6 — Allow-Listed Executor (safety boundary).

This file is the hard wall between the LLM's output and the host Docker
daemon. No matter what the LLM generates, only commands matched by these
patterns can actually run.

The patterns intentionally match the deterministic fallback ladder so the
LLM cannot propose anything our fallback wouldn't propose itself.
"""
from __future__ import annotations

import re
import shlex
import subprocess
from functools import lru_cache

from docker.errors import NotFound

from app.core.logging import get_logger
from app.services.execution.protection import assert_safe_to_prune

log = get_logger(__name__)


@lru_cache(maxsize=1)
def _client():
    """
    Docker client, built on first use.

    Lazy because `is_allowed()` is a pure pattern check that other
    modules need -- the verifier asks it whether a command may be written
    back -- and a module-level `docker.from_env()` made importing this
    module fail wherever the daemon is unreachable.
    """
    import docker

    return docker.from_env()


# ---------- pattern checks ----------

_RESTART_RE = re.compile(r'^client\.containers\.get\(["\'].+["\']\)\.restart\(\)$')
_KILL_RE = re.compile(r'^client\.containers\.get\(["\'].+["\']\)\.kill\(signal=["\']SIGKILL["\']\)$')

_ALLOWED_SHELL_PREFIXES = (
    "docker system prune -f",
    "docker system prune -f --volumes",
    "docker image prune -f",
    "docker network prune -f",
)


def is_allowed(command: str) -> bool:
    cmd = command.strip()
    if _RESTART_RE.match(cmd) or _KILL_RE.match(cmd):
        return True
    return any(cmd.startswith(p) for p in _ALLOWED_SHELL_PREFIXES)


# ---------- execution ----------

def execute(command: str, container_name: str) -> str:
    """
    Run `command` if allow-listed. Returns a result message.
    Raises ValueError if the command is not allowed.
    """
    cmd = command.strip()
    if not is_allowed(cmd):
        raise ValueError(f"Command blocked by allow-list: {cmd!r}")

    # Docker SDK: restart
    if _RESTART_RE.match(cmd):
        try:
            _client().containers.get(container_name).restart()
            return f"Container '{container_name}' restarted successfully."
        except NotFound:
            raise RuntimeError(f"Container '{container_name}' not found.")

    # Docker SDK: kill
    if _KILL_RE.match(cmd):
        try:
            _client().containers.get(container_name).kill(signal="SIGKILL")
            return f"Container '{container_name}' killed with SIGKILL."
        except NotFound:
            raise RuntimeError(f"Container '{container_name}' not found.")

    # Shell allow-list
    for prefix in _ALLOWED_SHELL_PREFIXES:
        if cmd.startswith(prefix):
            assert_safe_to_prune(cmd)  
            result = subprocess.run(
                shlex.split(cmd),
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
            details = (result.stdout or "").strip() or (result.stderr or "").strip() or "OK"
            return f"Executed: {cmd}. {details[:300]}"

    # Should never reach here due to is_allowed() check above
    raise ValueError("Unreachable.")
