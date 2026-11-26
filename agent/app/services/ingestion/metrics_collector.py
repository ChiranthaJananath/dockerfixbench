"""
Tier 0 — collect runtime metrics from a Docker container.

We do ONE non-streaming `stats(stream=False)` call per episode. Streaming
stats() would pin a thread per container, which is the bug the older
project would have run into if it had used metrics at all.
"""
from __future__ import annotations

import docker
from docker.models.containers import Container as DockerContainer

from app.core.logging import get_logger
from app.schemas.episode import ContainerMetrics

log = get_logger(__name__)


def collect_metrics(container: DockerContainer) -> ContainerMetrics:
    """Sample CPU/memory/network for a container. Never raises."""
    try:
        stats = container.stats(stream=False)
    except Exception as e:
        log.warning("metrics: stats() failed for %s: %s", container.name, e)
        return ContainerMetrics()

    try:
        cpu_pct = _cpu_percent(stats)
        mem_used = stats["memory_stats"].get("usage", 0) / (1024 * 1024)
        mem_limit = stats["memory_stats"].get("limit", 1) / (1024 * 1024)
        mem_pct = (mem_used / mem_limit * 100) if mem_limit else 0.0

        nets = stats.get("networks", {}) or {}
        rx = sum(n.get("rx_bytes", 0) for n in nets.values()) / (1024 * 1024)
        tx = sum(n.get("tx_bytes", 0) for n in nets.values()) / (1024 * 1024)

        return ContainerMetrics(
            cpu_percent=round(cpu_pct, 2),
            memory_used_mb=round(mem_used, 2),
            memory_limit_mb=round(mem_limit, 2),
            memory_percent=round(mem_pct, 2),
            network_rx_mb=round(rx, 3),
            network_tx_mb=round(tx, 3),
        )
    except Exception as e:
        log.warning("metrics: parse failed for %s: %s", container.name, e)
        return ContainerMetrics()


def _cpu_percent(stats: dict) -> float:
    """Docker-style CPU% — delta vs previous reading."""
    try:
        cpu = stats["cpu_stats"]
        pcpu = stats["precpu_stats"]
        cpu_delta = cpu["cpu_usage"]["total_usage"] - pcpu["cpu_usage"]["total_usage"]
        sys_delta = cpu.get("system_cpu_usage", 0) - pcpu.get("system_cpu_usage", 0)
        n = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or [1])
        if sys_delta > 0 and cpu_delta > 0:
            return (cpu_delta / sys_delta) * n * 100.0
    except Exception:
        pass
    return 0.0
