"""
Schema for a `LogEpisode` — the unit of analysis built by Tier 1.

Instead of looking at a single log line, the system aggregates a sliding
window of lines together with metrics and container state into ONE object,
which is then passed through the rest of the pipeline.
"""
import re
from datetime import datetime
from pydantic import BaseModel, Field


def normalize_text(text: str) -> str:
    """
    Strip volatile tokens from log text.

    A recurring error like "...timeout ... tick=27" and "...tick=28" must
    collapse to the SAME string, otherwise the cooldown never fires and
    the same fix is proposed on every tick.

    Lives at module level because three callers need exactly these rules:
    `normalized_signature()` below, the verifier deciding whether an error
    reappeared (one log line at a time), and the write-back success count
    re-deriving a normalised key from a stored raw signature. Any drift
    between them would silently break de-duplication.
    """
    s = text.lower()
    s = re.sub(r"0x[0-9a-f]+", "#", s)        # hex addresses
    s = re.sub(r"\d{4}-\d{2}-\d{2}[t ][\d:.]+", "#ts", s)  # timestamps
    s = re.sub(r"\d+", "#", s)                # any other number
    s = re.sub(r"\s+", " ", s).strip()
    return s


class ContainerMetrics(BaseModel):
    cpu_percent: float = 0.0
    memory_used_mb: float = 0.0
    memory_limit_mb: float = 0.0
    memory_percent: float = 0.0
    network_rx_mb: float = 0.0
    network_tx_mb: float = 0.0


class ContainerState(BaseModel):
    status: str
    exit_code: int | None = None
    restart_count: int = 0
    health_status: str | None = None
    image: str | None = None


class LogEpisode(BaseModel):
    container_name: str
    window_start: datetime
    window_end: datetime
    lines: list[str] = Field(default_factory=list)
    metrics: ContainerMetrics
    state: ContainerState

    def signature(self) -> str:
        """A short, stable string for matching this episode against past fixes."""
        last_lines = "\n".join(self.lines[-3:])
        return f"exit={self.state.exit_code}|{last_lines}"

    def normalized_signature(self) -> str:
        """
        Signature with volatile tokens removed — used for de-duplication
        and by the verifier to decide whether an error came back.
        """
        return normalize_text(self.signature())

    def as_prompt_text(self) -> str:
        """Compact human-readable rendering for LLM prompts."""
        return (
            f"Container: {self.container_name}\n"
            f"Status: {self.state.status} | exit_code: {self.state.exit_code} "
            f"| restarts: {self.state.restart_count}\n"
            f"CPU: {self.metrics.cpu_percent:.1f}% | "
            f"Memory: {self.metrics.memory_percent:.1f}% "
            f"({self.metrics.memory_used_mb:.0f}/{self.metrics.memory_limit_mb:.0f} MB)\n"
            f"--- Last log lines ---\n"
            + "\n".join(self.lines[-15:])
        )
