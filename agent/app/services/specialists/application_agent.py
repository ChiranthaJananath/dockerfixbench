from app.services.specialists.base import SpecialistAgent


class ApplicationSpecialist(SpecialistAgent):
    category = "application"
    namespace = "application"
    category_guidance = """\
Focus signals:
  - Language stack traces (Python, Node, Java, Go)
  - Unhandled exceptions
  - Repeated crash loop

Preferred actions:
  - Restart the container if the failure looks transient
  - Note in `reason` that the persistent fix is a code change,
    which is outside this system's scope"""
