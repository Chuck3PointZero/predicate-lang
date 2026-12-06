# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import importlib.util
import os
from pathlib import Path

import pytest

from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine
from predicate.runtime.capabilities import HostCapabilities, ResourceGrant
from predicate.runtime.ops import under


PROJECT = Path(__file__).resolve().parents[1] / "examples/agent_guard"
spec = importlib.util.spec_from_file_location("agent_guard_host", PROJECT / "host.py")
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)

POSIX_DESCRIPTORS = hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd
# GuardedWriter refuses to run without dir_fd and O_NOFOLLOW (for example on Windows),
# so the tests that write through it run only where it can.
posix_writer = pytest.mark.skipif(not POSIX_DESCRIPTORS,
                                  reason="GuardedWriter needs POSIX dir_fd and O_NOFOLLOW")


@pytest.fixture(scope="module")
def program():
    path, _, project = build(str(PROJECT))
    return load_program(path, project.root)


def workspace_grants():
    # Existing policy/path regressions deliberately grant the whole temp workspace
    # so the policy and descriptor safeguards are still independently exercised.
    return HostCapabilities("worker", {ResourceGrant("write", ".", recursive=True)})


def engine(program, role="backend"):
    return Engine(program, agent="worker", roles=[role])


@pytest.mark.parametrize("command", ["printf x>generated/client.ts",
    "printf x > generated/client.ts", "sh -c 'printf x > generated/client.ts'",
    "python -c 'print(1)'", "ls -la", "bad 'quote"])
def test_unsupported_shell_never_allows_execution(program, command):
    result = engine(program).hook("pre-tool-use", [("ToolCallProposed", {
        "agent": "worker", "tool": "shell", "args": {"cmd": command}})])
    assert result.verdict in ("block", "escalate")


@pytest.mark.parametrize("path", ["generated/client.ts", "scratch/../generated/client.ts",
    "./generated/./client.ts", "services/../generated/client.ts"])
def test_equivalent_protected_paths_are_blocked(program, path):
    result = engine(program).hook("pre-tool-use", [("ToolCallProposed", {
        "agent": "worker", "tool": "write", "args": {"path": path}})])
    assert result.verdict == "block"
    assert under(path, "generated/")


def test_missing_path_escalates(program):
    result = engine(program).hook("pre-tool-use", [("ToolCallProposed", {
        "agent": "worker", "tool": "write", "args": {}})])
    assert result.verdict == "escalate"


@posix_writer
def test_actual_writes_enforce_policy_and_canonical_paths(program, tmp_path):
    (tmp_path / "services").mkdir()
    (tmp_path / "generated").mkdir()
    (tmp_path / "scratch").mkdir()
    protected = tmp_path / "generated/client.ts"
    protected.write_text("original")
    with host.GuardedWriter(tmp_path, engine(program), capabilities=workspace_grants()) as writer:
        writer.write("scratch/../services/ok.txt", "allowed")
        assert (tmp_path / "services/ok.txt").read_text() == "allowed"
        with pytest.raises(PermissionError):
            writer.write("scratch/../generated/client.ts", "forbidden")
    assert protected.read_text() == "original"


@posix_writer
@pytest.mark.parametrize("path", ["../escape.txt", "/tmp/escape.txt", "", ".", "a\\b", "a\x00b"])
def test_workspace_escape_and_invalid_names_rejected(program, tmp_path, path):
    with host.GuardedWriter(tmp_path, engine(program), capabilities=workspace_grants()) as writer:
        with pytest.raises(ValueError):
            writer.write(path, "forbidden")


@posix_writer
def test_parent_and_leaf_symlinks_and_hard_links_are_rejected(program, tmp_path):
    (tmp_path / "services").mkdir()
    (tmp_path / "generated").mkdir()
    protected = tmp_path / "generated/client.ts"
    protected.write_text("original")
    (tmp_path / "services/parent").symlink_to("../generated", target_is_directory=True)
    (tmp_path / "services/leaf").symlink_to("../generated/client.ts")
    os.link(protected, tmp_path / "services/hard")
    with host.GuardedWriter(tmp_path, engine(program), capabilities=workspace_grants()) as writer:
        for path in ("services/parent/client.ts", "services/leaf", "services/hard"):
            with pytest.raises(OSError):
                writer.write(path, "forbidden")
    assert protected.read_text() == "original"


@posix_writer
def test_symlink_swap_between_authorization_and_open_is_rejected(program, tmp_path, monkeypatch):
    (tmp_path / "services").mkdir()
    (tmp_path / "generated").mkdir()
    protected = tmp_path / "generated/client.ts"
    protected.write_text("original")
    e = engine(program)
    original_hook = e.hook
    def hook(*args, **kwargs):
        result = original_hook(*args, **kwargs)
        (tmp_path / "services/target").symlink_to("../generated/client.ts")
        return result
    monkeypatch.setattr(e, "hook", hook)
    with host.GuardedWriter(tmp_path, e, capabilities=workspace_grants()) as writer:
        with pytest.raises(OSError):
            writer.write("services/target", "forbidden")
    assert protected.read_text() == "original"


@posix_writer
def test_exclusive_role_policy_applies_to_actual_write(program, tmp_path):
    (tmp_path / "api/schema").mkdir(parents=True)
    with host.GuardedWriter(tmp_path, engine(program, "frontend"), capabilities=workspace_grants()) as writer:
        with pytest.raises(PermissionError):
            writer.write("api/schema/user.proto", "forbidden")
    assert not (tmp_path / "api/schema/user.proto").exists()


@posix_writer
def test_invalid_text_does_not_truncate_an_existing_file(program, tmp_path):
    target = tmp_path / "ok.txt"
    target.write_text("original")
    with host.GuardedWriter(tmp_path, engine(program), capabilities=workspace_grants()) as writer:
        with pytest.raises(UnicodeEncodeError):
            writer.write("ok.txt", "\ud800")
    assert target.read_text() == "original"


@posix_writer
def test_explicit_grants_bound_structured_writes(program, tmp_path):
    (tmp_path / "services").mkdir()
    (tmp_path / "services_extra").mkdir()
    capabilities = HostCapabilities("worker", {ResourceGrant("write", "services", recursive=True)})
    with host.GuardedWriter(tmp_path, engine(program), capabilities=capabilities) as writer:
        writer.execute({"operation": "write", "path": "services/ok.txt", "content": "allowed"})
        assert (tmp_path / "services/ok.txt").read_text() == "allowed"
        for path in ("outside.txt", "services_extra/other.txt", "services/../outside.txt"):
            with pytest.raises(PermissionError):
                writer.write(path, "denied")
    assert not (tmp_path / "outside.txt").exists()
    assert not (tmp_path / "services_extra/other.txt").exists()


@posix_writer
def test_request_cannot_replace_grants_actor_or_policy(program, tmp_path):
    capabilities = HostCapabilities("worker", {ResourceGrant("write", "only.txt")})
    with host.GuardedWriter(tmp_path, engine(program), capabilities=capabilities) as writer:
        for extra in ("actor", "grants", "policy", "capabilities"):
            with pytest.raises(ValueError):
                writer.execute({"operation": "write", "path": "outside.txt", "content": "denied", extra: "replacement"})
        with pytest.raises(PermissionError):
            writer.write("outside.txt", "denied")
    assert not list(tmp_path.iterdir())


@posix_writer
def test_unknown_operation_is_rejected_even_if_host_granted_its_name(program, tmp_path):
    capabilities = HostCapabilities("worker", {ResourceGrant("unknown", ".", recursive=True)})
    with host.GuardedWriter(tmp_path, engine(program), capabilities=capabilities) as writer:
        with pytest.raises(PermissionError, match="unsupported"):
            writer.execute({"operation": "unknown", "path": "unused.txt", "content": "unused"})
    assert not list(tmp_path.iterdir())


@posix_writer
def test_empty_grants_and_actor_mismatch_fail_closed(program, tmp_path):
    with host.GuardedWriter(tmp_path, engine(program), capabilities=HostCapabilities("worker")) as writer:
        with pytest.raises(PermissionError):
            writer.write("unused.txt", "unused")
    with pytest.raises(ValueError, match="identity"):
        host.GuardedWriter(tmp_path, engine(program), capabilities=HostCapabilities("another"))
    assert not list(tmp_path.iterdir())


def test_grants_are_a_snapshot_and_do_not_imply_recursion():
    from dataclasses import FrozenInstanceError
    grants = {ResourceGrant("write", "one.txt")}
    capabilities = HostCapabilities("worker", grants)
    grants.add(ResourceGrant("write", "two.txt"))
    assert capabilities.authorize("write", "./one.txt") == "one.txt"
    for path in ("two.txt", "one.txt/child"):
        with pytest.raises(PermissionError):
            capabilities.authorize("write", path)
    with pytest.raises(FrozenInstanceError):
        capabilities.actor = "another"


@posix_writer
def test_escalated_policy_cannot_use_an_otherwise_valid_grant(program, tmp_path, monkeypatch):
    from types import SimpleNamespace
    e = engine(program)
    monkeypatch.setattr(e, "hook", lambda *args, **kwargs: SimpleNamespace(verdict="escalate"))
    with host.GuardedWriter(tmp_path, e, capabilities=workspace_grants()) as writer:
        with pytest.raises(PermissionError, match="escalate"):
            writer.write("unused.txt", "unused")
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(POSIX_DESCRIPTORS, reason="checks the refusal where POSIX descriptors are missing")
def test_guarded_writer_refuses_to_run_without_posix_descriptors(program, tmp_path):
    with pytest.raises(RuntimeError, match="requires POSIX dir_fd and O_NOFOLLOW"):
        host.GuardedWriter(tmp_path, engine(program), capabilities=workspace_grants())
