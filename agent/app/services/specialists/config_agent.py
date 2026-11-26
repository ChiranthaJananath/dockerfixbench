from app.services.specialists.base import SpecialistAgent


class ConfigSpecialist(SpecialistAgent):
    category = "config"
    namespace = "config"
    category_guidance = """\
Focus signals:
  - Missing or malformed environment variables
  - Image tag mismatch
  - Bad volume mount path
  - Permission-denied on mounted volume

Preferred actions:
  - Restart the container so the operator can correct config externally
  - Note in `reason` that the persistent fix is a config/env change,
    which is not a command we can execute from here"""
