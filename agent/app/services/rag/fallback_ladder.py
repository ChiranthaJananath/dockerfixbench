"""
Deterministic fallback ladder — used when RAG AND web both fail.

These commands are also the only ones the safe Executor will accept,
so this stays in sync with the safety allow-list.
"""
from __future__ import annotations

from typing import Tuple

from app.schemas.episode import LogEpisode


def deterministic_fix(episode: LogEpisode) -> Tuple[str, str]:
    """
    Returns (command, reason).

    Picks the safest reversible action based on episode signals.
    """
    blob = " ".join(episode.lines[-15:]).lower()
    name = episode.container_name

    # Disk-full → prune, WITHOUT --volumes.
    #
    # The volume flag is what makes a prune unrecoverable: prune removes
    # stopped containers first, which leaves their volumes unreferenced, and
    # then deletes those volumes. A stopped database loses its data in one
    # step. A plain prune reclaims stopped containers, unused networks and
    # dangling images, which is nearly always what filled the disk.
    #
    # This is the DETERMINISTIC ladder, so it is also the C0 baseline and the
    # fallback whenever the LLM is unavailable -- the path most likely to run
    # unattended, and therefore the last place to put an irreversible command.
    if "no space left on device" in blob or "disk full" in blob:
        return (
            "docker system prune -f",
            "Disk-full pattern detected; prune reclaims stopped containers, "
            "unused networks and dangling images. Volumes are deliberately "
            "left alone.",
        )

    # OOM → restart
    if "oomkilled" in blob or episode.state.exit_code == 137:
        return (
            f'client.containers.get("{name}").restart()',
            "OOM pattern detected; restart is the standard first action.",
        )

    # Stuck / unresponsive → kill (only if status indicates restarting/unhealthy)
    if episode.state.health_status == "unhealthy":
        return (
            f'client.containers.get("{name}").kill(signal="SIGKILL")',
            "Container marked unhealthy; SIGKILL forces a clean restart by docker.",
        )

    # Default safe action
    return (
        f'client.containers.get("{name}").restart()',
        "Fallback safe action: restart container.",
    )
