"""
TIER 1 — Sliding-Window Episode Builder.

The unit of analysis is a `LogEpisode` — a temporal window of log lines
plus metrics and container state.

WINDOWING is configurable on TWO independent axes (settings can be changed
at runtime via /api/v1/settings, so they are read fresh every call):

  EPISODE_WINDOW_SECONDS   time budget   (e.g. 30s or 10s)
  EPISODE_WINDOW_LINES     line budget   (e.g. 50 lines or 10 lines)
  EPISODE_WINDOW_MODE      "time" | "lines" | "hybrid"
        time   -> emit when the time budget elapses
        lines  -> emit when the line budget is reached
        hybrid -> emit on whichever happens first

  EPISODE_POST_ERROR_LINES after an error keyword, collect this many MORE
                           lines before emitting (trailing context).

Because the line budget can change at runtime we keep a plain list and
trim it ourselves rather than relying on a fixed-size deque.
"""
from __future__ import annotations

from datetime import datetime, timezone

from docker.models.containers import Container as DockerContainer

from app.core.config import settings
from app.schemas.episode import LogEpisode
from app.services.ingestion.metrics_collector import collect_metrics
from app.services.ingestion.state_inspector import inspect_state


# Cheap keyword pre-filter — a hint only; the Triage Agent has the final say.
ERROR_KEYWORDS = (
    "error", "exception", "fail", "failed", "fatal", "panic",
    "timeout", "refused", "crash", "exited", "killed", "oomkilled",
)


class EpisodeBuilder:
    def __init__(self, container_name: str):
        self.container_name = container_name
        self._lines: list[str] = []
        self._window_started: datetime = self._now()
        self._last_emit: datetime = self._now()
        self._lines_since_emit: int = 0
        self._error_seen: bool = False
        self._post_error_lines: int = 0

    # ---------- buffer ----------

    def add_line(self, line: str) -> None:
        self._lines.append(line)
        self._lines_since_emit += 1

        # Trim to the CURRENT line budget (may have changed at runtime).
        max_lines = max(1, settings.EPISODE_WINDOW_LINES)
        if len(self._lines) > max_lines:
            self._lines = self._lines[-max_lines:]

        is_error = self._is_error_line(line)
        if is_error and not self._error_seen:
            self._error_seen = True
            self._post_error_lines = 0
        elif self._error_seen:
            self._post_error_lines += 1

    # ---------- emit decision ----------

    def should_emit(self) -> bool:
        """
        Decide whether the current window is ready to become an episode.

        Two paths:
          ERROR path   -> once an error is seen, gather a little trailing
                          context (EPISODE_POST_ERROR_LINES) then emit.
          HEALTHY path -> heartbeat governed by EPISODE_WINDOW_MODE.
        """
        if not self._lines:
            return False

        elapsed = (self._now() - self._last_emit).total_seconds()

        # --- ERROR path: emit promptly, but with trailing context ---
        if self._error_seen:
            enough_context = self._post_error_lines >= settings.EPISODE_POST_ERROR_LINES
            # Safety timeout so a quiet container after an error still emits.
            context_timeout = elapsed >= min(settings.EPISODE_WINDOW_SECONDS, 10)
            return enough_context or context_timeout

        # --- HEALTHY path: heartbeat by time and/or line budget ---
        mode = settings.EPISODE_WINDOW_MODE.lower()
        by_time = elapsed >= settings.EPISODE_WINDOW_SECONDS
        by_lines = self._lines_since_emit >= settings.EPISODE_WINDOW_LINES

        if mode == "time":
            return by_time
        if mode == "lines":
            return by_lines
        # hybrid (default): whichever comes first
        return by_time or by_lines

    # ---------- build ----------

    def build(self, container: DockerContainer) -> LogEpisode:
        """Snapshot the current window into an immutable LogEpisode."""
        episode = LogEpisode(
            container_name=self.container_name,
            window_start=self._window_started,
            window_end=self._now(),
            lines=list(self._lines),
            metrics=collect_metrics(container),
            state=inspect_state(container),
        )
        self._reset()
        return episode

    # ---------- internals ----------

    @staticmethod
    def _is_error_line(line: str) -> bool:
        low = line.lower()
        return any(kw in low for kw in ERROR_KEYWORDS)

    def _reset(self) -> None:
        self._lines.clear()
        self._lines_since_emit = 0
        self._error_seen = False
        self._post_error_lines = 0
        self._window_started = self._now()
        self._last_emit = self._now()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)
