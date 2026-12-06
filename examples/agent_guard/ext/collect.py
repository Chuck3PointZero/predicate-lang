"""Host-side state for judgments that declare `collect` (spec §10.1).

`judge.pred` declares `test_looks_wrong` with `collect python "ext.collect:test_and_failure"`:
the rule only says which test (`ask test_looks_wrong(about: t)`), and the judgment worker calls this
function, outside any match, to read what the model needs. It may do I/O; rules may not.

The contract is `fn(about, state) -> dict`, returning the judgment's declared state
(`test_source`, `failure_output`).

This example's convention: `about` is `path::test_name`, relative to `$PREDICATE_WORKSPACE` (default:
the current directory); the test's source is the file at `path`, and its failure output is
`.test-output/<test_name>.txt` in the workspace, if the host put one there. A path that leaves the
workspace is refused.
"""
import os

_LIMIT = 20_000


def _inside(workspace, rel):
    full = os.path.realpath(os.path.join(workspace, rel))
    if os.path.commonpath([workspace, full]) != workspace:
        raise ValueError(f"{rel!r} is outside the workspace")
    return full


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(_LIMIT)
    except OSError:
        return ""


def test_and_failure(about, state):
    workspace = os.path.realpath(os.environ.get("PREDICATE_WORKSPACE", "."))
    path, _, name = about.partition("::")
    return {"test_source": _read(_inside(workspace, path)),
            "failure_output": _read(_inside(workspace, os.path.join(".test-output", (name or path) + ".txt")))}
