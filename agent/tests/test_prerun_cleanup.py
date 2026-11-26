"""
Pre-run cleanup.

A run killed mid-episode never reaches its `finally: docker rm -f`, so the
next run starts on a host carrying the last one's containers and volumes.
That is not just untidy: a leftover volume is a DANGLING volume, and every
`no_dangling_volumes` oracle reads one as "the fix did not work" -- so the
next run reports failures the previous crash caused.

A dangling volume that is NOT ours stops the run instead of being deleted.
Deleting a developer's volumes to make our own measurement come out is not
a trade the harness gets to make, and neither is reporting a false failure.
"""
from __future__ import annotations

import pytest

import eval.harness.run_eval as harness


class FakeDaemon:
    """
    Argv-level stand-in for `run_eval.docker` with an inventory it mutates.

    Removals actually take effect, so a test can assert on what is left as
    well as on what was called.
    """

    def __init__(self, containers=(), networks=(), volumes=(), dangling=(),
                 fail_on=()):
        self.containers = list(containers)
        self.networks = list(networks)
        self.volumes = list(volumes)
        self.dangling = list(dangling)
        self.fail_on = set(fail_on)
        self.calls: list[tuple] = []

    def __call__(self, *args, timeout=120):
        self.calls.append(tuple(args))

        if args[:2] == ("ps", "-a"):
            return 0, "\n".join(self.containers) + "\n", ""
        if args[:2] == ("network", "ls"):
            return 0, "\n".join(self.networks) + "\n", ""
        if args[:3] == ("volume", "ls", "-qf"):
            return 0, "\n".join(self.dangling) + "\n", ""
        if args[:2] == ("volume", "ls"):
            return 0, "\n".join(self.volumes) + "\n", ""

        if args[:2] == ("rm", "-f"):
            name = args[2]
            if name in self.fail_on:
                return 1, "", f"cannot remove {name}"
            self.containers = [c for c in self.containers if c != name]
            return 0, name, ""
        if args[:2] == ("network", "rm"):
            name = args[2]
            if name in self.fail_on:
                return 1, "", f"network {name} has active endpoints"
            self.networks = [n for n in self.networks if n != name]
            return 0, name, ""
        if args[:3] == ("volume", "rm", "-f"):
            name = args[3]
            if name in self.fail_on:
                return 1, "", f"volume {name} is in use"
            self.volumes = [v for v in self.volumes if v != name]
            self.dangling = [v for v in self.dangling if v != name]
            return 0, name, ""

        return 0, "", ""

    def removals(self) -> list[str]:
        """The names this daemon was asked to remove, in order."""
        out = []
        for call in self.calls:
            if call[:2] == ("rm", "-f"):
                out.append(call[2])
            elif call[:2] == ("network", "rm"):
                out.append(call[2])
            elif call[:3] == ("volume", "rm", "-f"):
                out.append(call[3])
        return out


@pytest.fixture
def cleanup(monkeypatch):
    def run(daemon: FakeDaemon):
        monkeypatch.setattr(harness, "docker", daemon)
        return harness.cleanup_leftover_resources()

    return run


# ----------------------------------------------------------------------
# What gets removed
# ----------------------------------------------------------------------


def test_leftovers_from_a_killed_run_are_removed(cleanup, capsys):
    daemon = FakeDaemon(
        containers=["dfb-oom-exit137-001-861f15c4", "dfb-app-crashloop-003-aa11"],
        networks=["dfb-net-001-net"],
        volumes=["dfb-disk-nospace-004-vol"],
    )
    removed = cleanup(daemon)

    assert removed["containers"] == ["dfb-oom-exit137-001-861f15c4",
                                     "dfb-app-crashloop-003-aa11"]
    assert removed["networks"] == ["dfb-net-001-net"]
    assert removed["volumes"] == ["dfb-disk-nospace-004-vol"]
    assert removed["n_total"] == 4

    assert daemon.containers == [] and daemon.networks == [] and daemon.volumes == []
    assert "removed 4 leftover resource(s)" in capsys.readouterr().err


def test_nothing_that_is_not_ours_is_touched(cleanup):
    """
    The prefix is the whole safety argument: everything the harness creates
    carries it, so anything without it belongs to the developer.
    """
    daemon = FakeDaemon(
        containers=["my-pgvector-5433", "dfb-oom-001-abcd", "test-2", "my-apline"],
        networks=["bridge", "host", "none", "dfb-oom-001-net"],
        volumes=["pgdata", "dfb-oom-001-vol", "my_project_node_modules"],
    )
    removed = cleanup(daemon)

    assert daemon.removals() == ["dfb-oom-001-abcd", "dfb-oom-001-net",
                                 "dfb-oom-001-vol"]
    assert removed["n_total"] == 3
    assert "my-pgvector-5433" in daemon.containers
    assert "pgdata" in daemon.volumes
    assert set(daemon.networks) == {"bridge", "host", "none"}


def test_a_clean_host_reports_nothing_removed(cleanup, capsys):
    removed = cleanup(FakeDaemon(containers=["my-pgvector-5433"]))

    assert removed["n_total"] == 0
    assert removed["containers"] == []
    assert "removed 0 leftover resource(s)" in capsys.readouterr().err


def test_a_removal_that_fails_is_reported_and_not_counted(cleanup, capsys):
    """
    One stubborn resource must not abort the cleanup of the rest, and must
    not be counted as removed either.
    """
    daemon = FakeDaemon(
        containers=["dfb-stuck-001", "dfb-fine-002"],
        fail_on=["dfb-stuck-001"],
    )
    removed = cleanup(daemon)

    assert removed["containers"] == ["dfb-fine-002"]
    assert removed["n_total"] == 1
    assert "could not remove container dfb-stuck-001" in capsys.readouterr().err
    assert daemon.removals() == ["dfb-stuck-001", "dfb-fine-002"], "both attempted"


# ----------------------------------------------------------------------
# Foreign dangling volumes stop the run
# ----------------------------------------------------------------------


def test_a_dangling_volume_that_is_not_ours_stops_the_run(cleanup):
    """
    It would make every no_dangling_volumes oracle report failure, so the
    run would publish failures it did not cause.
    """
    daemon = FakeDaemon(volumes=["abandoned_build_cache"],
                        dangling=["abandoned_build_cache"])

    with pytest.raises(RuntimeError) as excinfo:
        cleanup(daemon)

    message = str(excinfo.value)
    assert "abandoned_build_cache" in message
    assert "no_dangling_volumes" in message
    assert "disposable" in message
    # and it was NOT deleted on our way out
    assert daemon.volumes == ["abandoned_build_cache"]
    assert daemon.removals() == []


def test_our_own_dangling_volumes_do_not_trip_the_check(cleanup):
    """
    Checked after our own removals, so a leftover of ours is cleaned up
    rather than treated as an obstacle.
    """
    daemon = FakeDaemon(volumes=["dfb-disk-004-vol"], dangling=["dfb-disk-004-vol"])

    removed = cleanup(daemon)

    assert removed["volumes"] == ["dfb-disk-004-vol"]
    assert daemon.dangling == []


def test_the_foreign_volume_list_is_truncated_but_counted(cleanup):
    many = [f"orphan_{i}" for i in range(14)]
    daemon = FakeDaemon(volumes=many, dangling=many)

    with pytest.raises(RuntimeError, match="14 dangling volume"):
        cleanup(daemon)


def test_cleanup_before_run_exits_cleanly_instead_of_raising(monkeypatch):
    """
    At the CLI boundary an obstacle is a message, not a traceback.
    """
    daemon = FakeDaemon(volumes=["orphan"], dangling=["orphan"])
    monkeypatch.setattr(harness, "docker", daemon)

    with pytest.raises(SystemExit) as excinfo:
        harness.cleanup_before_run()

    assert "orphan" in str(excinfo.value)


# ----------------------------------------------------------------------
# When it runs
# ----------------------------------------------------------------------


def test_it_runs_before_the_first_arm_of_a_writeback_experiment():
    import inspect

    source = inspect.getsource(harness.run_writeback_experiment)
    assert "cleanup_before_run()" in source
    # before the seed snapshot, which is before any arm
    assert source.index("cleanup_before_run()") < source.index("snapshot_kb(")


def test_it_runs_before_an_ordinary_real_run_but_not_for_a_dry_run():
    import inspect

    source = inspect.getsource(harness.main)
    assert source.count("cleanup_before_run()") == 1

    dry, real = source.split("elif args.writeback:")
    assert "cleanup_before_run()" not in dry, \
        "a dry run touches no Docker daemon, so it must not try to clean one"
    assert "cleanup_before_run()" in real
    # paired with the database guard: both are real-run-only preconditions
    assert "guard_database(args.allow_live_db)" in real


def test_the_prefix_is_the_one_the_harness_actually_uses():
    """
    If run_scenario ever stopped naming containers "dfb-...", the cleanup
    would quietly start skipping them.
    """
    import inspect

    assert harness.HARNESS_PREFIX == "dfb-"
    assert 'f"dfb-{scenario' in inspect.getsource(harness.run_scenario)


# ----------------------------------------------------------------------
# --only
# ----------------------------------------------------------------------


def test_only_selects_scenarios_by_id_and_rejects_unknown_ones():
    """
    --limit takes the head of the file, so a subset silently becomes a
    different subset when the file changes. --only names what it wants.
    """
    import inspect

    source = inspect.getsource(harness.main)
    assert '"--only"' in source
    # applied after the other filters, before --limit
    assert source.index("if args.fault_class:") < source.index("if args.only:")
    assert source.index("if args.only:") < source.index("if args.limit:")
    # an unknown id stops the run instead of shrinking it
    assert "no such scenario id(s)" in source
