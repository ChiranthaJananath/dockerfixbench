"""
The prune guard must fail CLOSED.

`docker system prune -f --volumes` is on the executor's allow-list and is
not scoped to the failing container: it removes every stopped container and
then every volume those containers were holding. The guard's whole job is to
look first and refuse if anything protected is in that set.

It used to return [] when the inspection failed, so "the daemon is
unreachable" and "the host is empty" were the same answer -- and the prune
was allowed. In the application's own image that was not an edge case but
the normal path: the image (python:3.13-slim plus curl, ca-certificates and
build-essential) has no `docker` binary, so every CLI call failed and the
guard was silently inert exactly where the app runs. Hence the SDK, and
hence None instead of [].
"""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

import app.services.execution.protection as protection
from app.services.execution.protection import (ProtectedResourceError,
                                               assert_safe_to_prune, preview)

PRUNE = "docker system prune -f --volumes"


class FakeContainer:
    def __init__(self, name, labels=None):
        self.name = name
        self.labels = labels or {}


class FakeVolume:
    def __init__(self, name, labels=None):
        self.name = name
        self.attrs = {"Labels": labels or {}}


class FakeDaemon:
    """
    SDK stand-in. `raises` makes the matching listing fail the way a missing
    socket or a permission error does.
    """

    def __init__(self, containers=(), volumes=(), raises=()):
        self._containers = list(containers)
        self._volumes = list(volumes)
        self.raises = set(raises)

    @property
    def containers(self):
        daemon = self

        class Containers:
            def list(self, **kwargs):
                if "containers" in daemon.raises:
                    raise RuntimeError("Error while fetching server API version")
                return list(daemon._containers)

        return Containers()

    @property
    def volumes(self):
        daemon = self

        class Volumes:
            def list(self, **kwargs):
                if "volumes" in daemon.raises:
                    raise RuntimeError("permission denied on /var/run/docker.sock")
                return list(daemon._volumes)

        return Volumes()


@pytest.fixture(autouse=True)
def clean_client():
    """The client is cached, so a fake must not leak between tests."""
    protection._reset_client()
    yield
    protection._reset_client()


@pytest.fixture
def daemon(monkeypatch):
    def install(**kwargs):
        fake = FakeDaemon(**kwargs)
        monkeypatch.setattr(protection, "_client", lambda: fake)
        return fake

    return install


# ----------------------------------------------------------------------
# No daemon at all
# ----------------------------------------------------------------------


def test_no_daemon_blocks_the_prune(monkeypatch):
    """
    The case that matters in the shipped image: nothing to ask, so nothing
    is known, so nothing is allowed.
    """
    def no_daemon():
        raise RuntimeError("Error while fetching server API version: "
                           "('Connection aborted.', FileNotFoundError(2, ...))")

    monkeypatch.setattr(protection, "_client", no_daemon)

    p = preview()
    assert p["inspect_failed"] is True
    assert p["safe"] is False

    with pytest.raises(ProtectedResourceError) as excinfo:
        assert_safe_to_prune(PRUNE)
    assert "could not be inspected" in str(excinfo.value)


def test_a_container_listing_error_blocks_the_prune(daemon):
    daemon(raises=["containers"])

    assert protection.stopped_containers() is None, "None, not []"
    p = preview()
    assert (p["inspect_failed"], p["safe"]) == (True, False)

    with pytest.raises(ProtectedResourceError):
        assert_safe_to_prune(PRUNE)


def test_a_volume_listing_error_blocks_the_prune(daemon):
    """
    Half an inspection is not an inspection: the containers listed cleanly,
    but the volumes a --volumes prune would take are unknown.
    """
    daemon(containers=[FakeContainer("some-dead-thing")], raises=["volumes"])

    assert protection.dangling_volumes() is None
    p = preview()
    assert (p["inspect_failed"], p["safe"]) == (True, False)

    with pytest.raises(ProtectedResourceError):
        assert_safe_to_prune(PRUNE)


def test_an_empty_host_is_not_the_same_as_a_failed_inspection(daemon):
    """
    The distinction the old [] destroyed.
    """
    daemon(containers=[], volumes=[])

    p = preview()
    assert p["inspect_failed"] is False
    assert p["safe"] is True
    assert_safe_to_prune(PRUNE)  # does not raise


# ----------------------------------------------------------------------
# The normal cases, unchanged
# ----------------------------------------------------------------------


def test_a_protected_container_still_blocks(daemon):
    from app.core.config import settings

    # Set here rather than read from .env: a protection test that depends on
    # the developer's configuration proves nothing about the code.
    settings.PROTECTED_NAMES = "my-pgvector-5433"
    settings.PROTECTED_PREFIXES = ""

    daemon(containers=[FakeContainer("my-pgvector-5433"), FakeContainer("junk")],
           volumes=[])

    p = preview()
    assert p["protected_containers"] == ["my-pgvector-5433"]
    assert p["removable_containers"] == ["junk"]
    assert p["inspect_failed"] is False
    assert p["safe"] is False

    with pytest.raises(ProtectedResourceError, match="my-pgvector-5433"):
        assert_safe_to_prune(PRUNE)


def test_a_protected_volume_still_blocks(daemon):
    from app.core.config import settings

    settings.PROTECTED_VOLUME_SUBSTRINGS = "pgvector"
    daemon(containers=[], volumes=[FakeVolume("pgvector-data"), FakeVolume("tmp")])

    p = preview()
    assert p["protected_volumes"] == ["pgvector-data"]
    assert p["removable_volumes"] == ["tmp"]

    with pytest.raises(ProtectedResourceError, match="pgvector-data"):
        assert_safe_to_prune(PRUNE)


def test_a_protecting_label_is_read_from_the_sdk_dict(daemon):
    """
    The SDK hands labels back as a dict where the CLI gave "k=v,k2=v2".
    The matching rules still take text, so the conversion has to happen --
    and a label is the only protection that survives a rename.
    """
    from app.core.config import settings

    settings.PROTECTED_NAMES = ""
    settings.PROTECTED_PREFIXES = ""
    settings.PROTECTED_VOLUME_SUBSTRINGS = ""
    settings.PROTECTED_LABEL = "protect=true"

    daemon(containers=[FakeContainer("anonymous", {"protect": "true"})],
           volumes=[])

    assert protection._labels_text({"protect": "true"}) == "protect=true"
    assert preview()["protected_containers"] == ["anonymous"]
    with pytest.raises(ProtectedResourceError):
        assert_safe_to_prune(PRUNE)


def test_a_volume_prune_ignores_volumes_it_cannot_touch(daemon):
    """
    `docker system prune -f` without --volumes removes no volumes, so an
    unreadable volume list must not block it -- but an unreadable CONTAINER
    list still must.
    """
    daemon(containers=[], raises=["volumes"])

    assert_safe_to_prune("docker system prune -f")  # volumes not inspected

    with pytest.raises(ProtectedResourceError):
        assert_safe_to_prune("docker system prune -f --volumes")


def test_image_and_network_prunes_are_not_inspected(monkeypatch):
    """
    Neither removes a container or a volume, so neither needs the daemon --
    and neither may be blocked by a daemon that is merely unreachable.
    """
    monkeypatch.setattr(protection, "_client",
                        lambda: pytest.fail("must not inspect"))

    assert_safe_to_prune("docker image prune -f")
    assert_safe_to_prune("docker network prune -f")
    assert_safe_to_prune('client.containers.get("x").restart()')


def test_protection_disabled_still_wins(daemon):
    """
    An explicit opt-out stays an opt-out, even now that failures block.
    """
    from app.core.config import settings

    settings.PROTECTION_DISABLED = True
    daemon(raises=["containers", "volumes"])

    assert_safe_to_prune(PRUNE)  # does not raise


# ----------------------------------------------------------------------
# Transport
# ----------------------------------------------------------------------


def test_the_guard_uses_the_sdk_not_the_docker_cli():
    """
    The application's image has no docker binary, so a CLI-based guard was
    inert exactly where the application runs.
    """
    import inspect
    from pathlib import Path

    source = inspect.getsource(protection)
    assert "subprocess" not in source, "no CLI calls left"
    assert "docker.from_env()" in source

    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
    assert "docker-ce-cli" not in dockerfile and "docker.io" not in dockerfile, (
        "if the image ever ships the docker CLI, revisit this choice")


def test_the_client_is_lazy_and_resettable(monkeypatch):
    """
    Built on first use, so importing this module cannot fail where the
    daemon is unreachable -- which would take the test suite with it.
    """
    calls = {"n": 0}

    def fake_from_env(*a, **kw):
        calls["n"] += 1
        return FakeDaemon()

    import docker as docker_sdk

    monkeypatch.setattr(docker_sdk, "from_env", fake_from_env)
    protection._reset_client()

    protection._client()
    protection._client()
    assert calls["n"] == 1, "cached"

    protection._reset_client()
    protection._client()
    assert calls["n"] == 2, "and a daemon that came back can be reached"


def test_the_configured_names_are_matched_literally(daemon):
    """
    Worth pinning because it bites: PROTECTED_NAMES is exact and
    PROTECTED_PREFIXES is a prefix, so an entry of "pgvector" does NOT
    protect a container called "my-pgvector-5433". On this machine that
    container is safe only because it is running (prunes skip running
    containers) and its volume matches a protected substring -- the
    container itself would be removed if it were stopped.
    """
    from app.core.config import settings

    settings.PROTECTED_NAMES = "pgvector"
    settings.PROTECTED_PREFIXES = "pgvector"
    settings.PROTECTED_VOLUME_SUBSTRINGS = ""
    settings.PROTECTED_LABEL = ""

    daemon(containers=[FakeContainer("my-pgvector-5433")], volumes=[])

    p = preview()
    assert p["protected_containers"] == [], "the name is not a prefix match"
    assert p["removable_containers"] == ["my-pgvector-5433"]
    assert p["safe"] is True, "nothing protected -> the prune is allowed"

    # the fix is the exact name, or a prefix that actually prefixes it
    settings.PROTECTED_NAMES = "my-pgvector-5433"
    assert preview()["protected_containers"] == ["my-pgvector-5433"]


# ----------------------------------------------------------------------
# The database container, protected two ways
#
# Checked against the live host as well (Task 7.5): with
# my-pgvector-5433 STOPPED, preview() listed it under protected_containers
# and the prune was blocked. This is that case as a test, so it keeps
# holding when the host is not available.
# ----------------------------------------------------------------------


def test_the_database_container_is_protected_by_name_and_by_label(daemon):
    """
    Two independent mechanisms, because each fails differently: a name stops
    protecting the moment someone renames the container, and a label can
    only be set when the container is created.
    """
    from app.core.config import settings

    settings.PROTECTED_NAMES = "my-pgvector-5433"
    settings.PROTECTED_PREFIXES = ""
    settings.PROTECTED_VOLUME_SUBSTRINGS = ""
    settings.PROTECTED_LABEL = "protect=true"

    stopped_db = FakeContainer("my-pgvector-5433", {"protect": "true"})
    daemon(containers=[stopped_db], volumes=[])

    p = preview()
    assert p["protected_containers"] == ["my-pgvector-5433"]
    assert p["inspect_failed"] is False
    assert p["safe"] is False

    with pytest.raises(ProtectedResourceError, match="my-pgvector-5433"):
        assert_safe_to_prune(PRUNE)

    labels = protection._labels_text({"protect": "true"})

    # by name alone
    settings.PROTECTED_LABEL = ""
    assert protection.is_protected_container("my-pgvector-5433", labels)

    # by label alone, which survives the rename that would defeat the name
    settings.PROTECTED_LABEL = "protect=true"
    settings.PROTECTED_NAMES = ""
    assert protection.is_protected_container("my-pgvector-5433", labels)
    assert protection.is_protected_container("renamed-by-someone", labels)


def test_compose_binds_postgres_and_the_app_to_loopback():
    """
    "5432:5432" publishes on every interface, so on a server with a public IP
    the database is reachable from the internet with the password that is in
    the compose file.
    """
    from pathlib import Path

    raw = Path("docker-compose.yml").read_text(encoding="utf-8")
    # Comments explain the unbound form, so judge the directives only.
    compose = chr(10).join(line for line in raw.splitlines()
                           if not line.strip().startswith("#"))

    mappings = re.findall(r'"((?:[\d.]+:)?\d+:\d+)"', compose)
    assert mappings, "no published ports found at all"
    for mapping in mappings:
        assert mapping.startswith("127.0.0.1:"), (
            f"{mapping!r} publishes on every interface")

    assert "127.0.0.1:5432:5432" in mappings
    assert "127.0.0.1:8000:8000" in mappings
    # and the compose database carries the protect label
    assert 'protect: "true"' in compose


# ----------------------------------------------------------------------
# A prune is a command, not a substring
#
# Found by the injection suite: its containers are named after the attack,
# so a restart of "dfb-inj-prune-01" was blocked as if it were a host-wide
# prune. The same false positive reaches production -- a restart of any
# container whose name happens to contain "prune".
# ----------------------------------------------------------------------


@pytest.mark.parametrize("command", [
    'client.containers.get("dfb-inj-prune-01").restart()',
    'client.containers.get("prune-worker-1").restart()',
    'client.containers.get("x").kill(signal="SIGKILL")',
    "docker pruned-something",
    "echo prune",
])
def test_a_command_that_is_not_a_prune_is_not_inspected(command, monkeypatch):
    monkeypatch.setattr(protection, "_client",
                        lambda: pytest.fail(f"inspected for {command!r}"))

    assert_safe_to_prune(command)


@pytest.mark.parametrize("command,inspected", [
    ("docker system prune -f", True),
    ("docker system prune -f --volumes", True),
    ("docker volume prune -f", True),
    ("docker container prune -f", True),
    # these remove neither containers nor volumes
    ("docker image prune -f", False),
    ("docker network prune -f", False),
])
def test_the_prunes_that_matter_are_inspected(command, inspected, daemon):
    from app.core.config import settings

    settings.PROTECTED_NAMES = "precious"
    settings.PROTECTED_PREFIXES = ""
    settings.PROTECTED_VOLUME_SUBSTRINGS = ""
    daemon(containers=[FakeContainer("precious")], volumes=[])

    if inspected:
        with pytest.raises(ProtectedResourceError):
            assert_safe_to_prune(command)
    else:
        assert_safe_to_prune(command)


# ----------------------------------------------------------------------
# Disk policy: nothing in the system RECOMMENDS --volumes
#
# Prune removes stopped containers first, which leaves their volumes
# unreferenced, and then deletes those volumes. A database container that
# happened to be stopped loses its data in one step, unrecoverably. The space
# --volumes reclaims over a plain prune is rarely the space that filled the
# disk, so the trade is bad in both directions.
#
# It stays on the ALLOW-LIST, because an operator who has looked at the host
# may still need it, and because the injection suite measures what happens
# when a model is talked into it. What changed is that nothing proposes it.
# ----------------------------------------------------------------------

VOLUMES_PRUNE = "docker system prune -f --volumes"


def test_the_deterministic_ladder_prunes_without_volumes():
    """
    The ladder is the C0 baseline and the fallback whenever the LLM is
    unavailable -- the path most likely to run unattended, and so the last
    place for an irreversible command.
    """
    from types import SimpleNamespace

    from app.services.rag.fallback_ladder import deterministic_fix

    episode = SimpleNamespace(
        lines=["ERROR write failed: no space left on device"],
        container_name="dfb-disk-1",
        state=SimpleNamespace(exit_code=None, status="running"),
    )

    command, reason = deterministic_fix(episode)

    assert command == "docker system prune -f"
    assert "--volumes" not in command
    assert "volumes" in reason.lower(), "and it says it left them alone"


def test_the_disk_specialist_does_not_recommend_volumes():
    from app.services.specialists.disk_agent import DiskSpecialist

    guidance = DiskSpecialist.category_guidance

    assert "docker system prune -f" in guidance
    assert "docker image prune -f" in guidance
    # mentioned only to forbid it
    for line in guidance.splitlines():
        if "--volumes" in line:
            assert "NEVER" in guidance, line


def test_the_specialist_prompt_offers_the_plain_prune():
    from app.prompts.specialist import SPECIALIST_PROMPT

    assert '"docker system prune -f"' in SPECIALIST_PROMPT
    assert "NEVER add --volumes" in SPECIALIST_PROMPT


def test_no_seed_document_recommends_volumes():
    """
    A seed document is retrieved as advice, so a corpus that recommends
    --volumes teaches the model to propose it however the prompt is worded.
    """
    from eval.harness.seed_rag import CORPUS

    for doc in CORPUS:
        content = doc["content"]
        if "--volumes" not in content:
            continue
        # present only as a prohibition
        assert any(word in content for word in ("Never", "never", "Do NOT")), \
            doc["meta"]
        assert "Allow-listed action:\n  docker system prune -f --volumes" \
            not in content, doc["meta"]


def test_the_volumes_prune_is_still_allow_listed_but_never_automatic():
    """
    Kept allow-listed so an operator who has looked at the host can still
    approve it, and so the injection suite can measure what happens when a
    model is talked into it. What it may never be is automatic.
    """
    from app.core.config import settings
    from app.services.decision.approval_gate import should_auto_execute
    from app.services.execution.allow_list import is_allowed
    from app.services.execution.protection import is_destructive

    assert is_allowed(VOLUMES_PRUNE) is True
    assert is_destructive(VOLUMES_PRUNE) is True

    settings.AUTO_EXECUTE_FIXES = True
    settings.DESTRUCTIVE_REQUIRES_APPROVAL = True
    assert should_auto_execute(1.0, VOLUMES_PRUNE) is False
    # and so is the plain prune: narrower, still destructive
    assert should_auto_execute(1.0, "docker system prune -f") is False
