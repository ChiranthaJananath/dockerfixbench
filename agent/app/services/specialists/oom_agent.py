from app.services.specialists.base import SpecialistAgent


class OOMSpecialist(SpecialistAgent):
    category = "oom"
    namespace = "oom"
    category_guidance = """\
Focus signals:
  - Exit code 137 / OOMKilled
  - Memory usage at or above limit
  - Repeated restarts under memory pressure

Preferred actions:
  - Restart the container (immediate symptom relief)
  - Note in `reason` that the persistent fix is raising the container's
    memory limit; that is NOT a command we are allowed to execute."""
