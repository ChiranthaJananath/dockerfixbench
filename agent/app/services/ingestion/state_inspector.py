"""
Tier 0 — read structural state of a Docker container via `docker inspect`.

This gives us exit codes, restart counts, health-check status, and image —
all of which are critical signals the older project ignored.
"""
from __future__ import annotations

from docker.models.containers import Container as DockerContainer

from app.core.logging import get_logger
from app.schemas.episode import ContainerState

log = get_logger(__name__)


def inspect_state(container: DockerContainer) -> ContainerState:
    """Snapshot container state. Never raises — falls back to safe defaults."""
    try:
        container.reload()
        attrs = container.attrs or {}
        state = attrs.get("State", {}) or {}

        exit_code = state.get("ExitCode")
        # When the container is running, ExitCode is meaningless — null it out.
        if state.get("Status") == "running":
            exit_code = None

        health = (state.get("Health") or {}).get("Status")  # may be None

        return ContainerState(
            status=state.get("Status", "unknown"),
            exit_code=exit_code,
            restart_count=int(attrs.get("RestartCount", 0)),
            health_status=health,
            image=(attrs.get("Config") or {}).get("Image"),
        )
    except Exception as e:
        log.warning("inspect_state failed for %s: %s", container.name, e)
        return ContainerState(status="unknown")
