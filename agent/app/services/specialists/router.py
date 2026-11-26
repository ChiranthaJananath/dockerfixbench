"""
Specialist Router (Tier 3 dispatch).

Maps a triage category to the right specialist instance. The instances are
created once and reused — they hold no per-request state.
"""
from __future__ import annotations

from app.services.specialists.application_agent import ApplicationSpecialist
from app.services.specialists.base import SpecialistAgent
from app.services.specialists.config_agent import ConfigSpecialist
from app.services.specialists.dependency_agent import DependencySpecialist
from app.services.specialists.disk_agent import DiskSpecialist
from app.services.specialists.network_agent import NetworkSpecialist
from app.services.specialists.oom_agent import OOMSpecialist


_REGISTRY: dict[str, SpecialistAgent] = {
    "network": NetworkSpecialist(),
    "oom": OOMSpecialist(),
    "disk": DiskSpecialist(),
    "dependency": DependencySpecialist(),
    "config": ConfigSpecialist(),
    "application": ApplicationSpecialist(),
}

# Default when triage returns "unknown"
_DEFAULT = _REGISTRY["application"]


def get_specialist(category: str) -> SpecialistAgent:
    return _REGISTRY.get(category, _DEFAULT)
