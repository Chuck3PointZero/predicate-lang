# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

import gc
from clips._clips import ffi, lib
from predicate.compiler import build, load_program
from predicate.runtime.engine import Engine


def test_native_focus_matching_fact_release_and_truth_maintenance(tmp_path, recwarn):
    # This exercises the private native calls and release workaround through the
    # actual compiler/engine, rather than asserting implementation source text.
    assert len(ffi.typeof(lib.ReleaseFact).args) in (1, 2)
    (tmp_path / "predicate.toml").write_text('[engine]\nfocus=["m"]\n')
    (tmp_path / "m.pred").write_text("""module m
template Input: state, input { n: int }
template Derived: state { n: int }
rule derive
when
 Input(n: n)
 check n > 0
then
 assert Derived(n: n)
end
""")
    generated, _, project = build(str(tmp_path))
    e=Engine(load_program(generated,project.root))
    for i in range(1,101):
        f=e.assert_input("Input",{"n":i})
        assert e.run().quiescent
        assert e.facts("Derived")[0].n == i
        e._modify(f,{"n":i+1})
        e.run()
        assert e.facts("Derived")[0].n == i+1
        e.retract(f)
        assert not e.facts("Derived")
    e._purge()
    gc.collect()
    assert not [w for w in recwarn if "unraisable" in str(w.category).lower()]
