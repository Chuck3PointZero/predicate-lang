# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from test_diagnostics import compile_src


@pytest.mark.parametrize("decls", [
 'fn f(n: int) -> int = f(n)',
 'fn f(n: int) -> int = g(n)\nfn g(n: int) -> int = f(n)',
 'fn f(n: int) -> int = if n > 0 then 1 else f(n)',
 'fn f(n: int) -> int = sum([f(x) for x in range(n)])',
 'fn f(n: int) -> int = fold([n], 0, (a, x) => a + f(x))',
 'pred f(n: int) = g(n)\npred g(n: int) = f(n)',
])
def test_recursive_call_graphs_are_rejected(decls):
    ds = compile_src("module guard\n" + decls + "\n")
    errs = [d for d in ds if d.severity == "error"]
    assert any("recurs" in d.message and d.span for d in errs), ds


def test_acyclic_forward_calls_are_valid():
    ds = compile_src("module guard\nfn f(n: int) -> int = g(n)\nfn g(n: int) -> int = n + 1\n")
    assert not [d for d in ds if d.severity == "error"], ds


def test_cross_module_mutual_recursion():
    ds = compile_src("module guard\nuse other.*\nfn f(n: int) -> int = g(n)\n", extra={
        "other.pred": "module other\nuse guard.*\nfn g(n: int) -> int = f(n)\n"})
    assert any("recurs" in d.message for d in ds if d.severity == "error")
