from app.services.specialists.base import SpecialistAgent


class DependencySpecialist(SpecialistAgent):
    category = "dependency"
    namespace = "dependency"
    category_guidance = """\
Focus signals:
  - Upstream service unreachable (DB, cache, queue, external API)
  - Connection refused on a sibling container
  - Health check on a depended-on service failing

Preferred actions:
  - Restart THIS container — most apps recover when the dependency returns
  - Do not attempt to restart the dependency itself; that is a separate concern"""
