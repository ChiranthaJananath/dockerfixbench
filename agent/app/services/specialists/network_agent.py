from app.services.specialists.base import SpecialistAgent


class NetworkSpecialist(SpecialistAgent):
    category = "network"
    namespace = "network"
    category_guidance = """\
Focus signals:
  - DNS resolution failures
  - "connection refused", "port already allocated"
  - timeouts and unreachable hosts
  - bridge / network mode mismatches

Preferred actions:
  - Restart the container if a port conflict resolved by recycle
  - Recreate the docker network only when explicit network corruption is shown
  - NEVER restart the host docker daemon"""
