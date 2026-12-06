# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import pytest
from test_diagnostics import compile_src


@pytest.mark.parametrize("call", ["starts_with(p)", "starts_with(p,p,p)", "len()", "len(p,p)",
    "range()", "range(1,2,3)", "slice([1],0)", "min()", "max()", "capture(re\"x\",p)"])
def test_invalid_builtin_arity_is_diagnosed(call):
    ds = compile_src(f'''module guard
use vocab.*
rule protect
when
 e = ProposedEdit(path: p)
 check {call}
then
 assert Deny(event: e, rule: "R", why: "invalid builtin")
end
''')
    errs = [d for d in ds if d.severity == "error"]
    assert any(d.code == "P0308" and d.span is not None for d in errs), ds


def test_supported_fixed_optional_and_variadic_arities():
    ds = compile_src('''module guard
fn valid(p: str) -> bool = starts_with(p, "a") and len(p) >= 0 and len(range(2)) == 2 and len(range(1,3)) == 2 and min(1,2,3) == 1 and max([1,2,3]) == 3 and slice([1,2],0,1) == [1]
''')
    assert not [d for d in ds if d.severity == "error"], ds
