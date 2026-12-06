# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""The checker rejects bad programs with the codes the spec names (§14.4)."""
import os
import textwrap

import pytest

from predicate.compiler import Compiler, Project
from predicate.errors import CheckFailed, PredError
from predicate.parser import parse_file

VOCAB = """
module vocab
const GENERATED_DIR: path = "generated/"
template ProposedEdit: event, input { agent: str; path: path }
template ProposedCommit: event, input { files: list[path]; tree: str }
template Approval: state, input { subject: str; role: str }
template Phase: state { proc: str; step: str; subject: str }
"""


def compile_src(src, extra=None, root="/tmp"):
    files, sources = [], {}
    for name, text in [("vocab.pred", VOCAB), ("m.pred", src)] + list((extra or {}).items()):
        text = textwrap.dedent(text)
        sources[name] = text
        files.append(parse_file(name, text))
    c = Compiler(Project(root, files, sources, {}))
    try:
        c.compile()
    except CheckFailed as e:
        return e.diags
    return c.diags


def codes(diags, severity=None):
    return [d.code for d in diags if severity is None or d.severity == severity]


def test_clean_program_has_no_errors():
    d = compile_src("""
        module guard
        use vocab.*
        rule r
        when
          e = ProposedEdit(path: p & under GENERATED_DIR)
        then
          assert Deny(event: e, rule: "R2", why: "{p} is generated")
        end
    """)
    assert codes(d, "error") == []


def test_P0201_variable_used_before_bound():
    d = compile_src("""
        module decide
        use vocab.*
        rule r
        when
          check k != ""
          c = ProposedCommit(tree: k)
        then
          assert Note(event: c, why: "x")
        end
    """)
    assert "P0201" in codes(d)


def test_P0302_under_on_a_list_slot():
    d = compile_src("""
        module guard
        use vocab.*
        rule r
        when
          c = ProposedCommit(files: under "api/schema/")
        then
          assert Note(event: c, why: "x")
        end
    """)
    assert "P0302" in codes(d)


def test_P0410_judgment_cannot_deny():
    d = compile_src("""
        module procedure
        use vocab.*
        judgment test_looks_wrong: yesno {
          question "Is the test wrong?"
          abstain ignore
          may_block false
        }
        rule r
        when
          Phase(step: "fix", subject: t)
          e = ProposedEdit()
          judged test_looks_wrong(about: t) == yes
        then
          assert Deny(event: e, rule: "R6", why: "test looks wrong")
        end
    """)
    assert "P0410" in codes(d)


def test_P0411_abstain_must_be_handled():
    d = compile_src("""
        module judge
        judgment explains_why: yesno {
          question "Why?"
          abstain note
          may_block false
        }
    """)
    assert "P0411" in codes(d)


def test_P0412_literal_threshold():
    d = compile_src("""
        module judge
        rule r
        when
          j = Judgment(q: "x", conf: c)
          check c > 0.9
        then
          assert Advice(about: "x", rule: "R", why: "y") keep
        end
    """)
    assert "P0412" in codes(d)


def test_P0502_extern_signature(tmp_path):
    (tmp_path / "ext_sig.py").write_text("def p_is_test_file(path, prefix):\n    return True\n")
    d = compile_src("""
        module procedure
        extern python "ext_sig" {
          pred p_is_test_file(path: path)
        }
    """, root=str(tmp_path))
    assert "P0502" in codes(d)


def test_P0203_not_imported():
    d = compile_src("""
        module guard
        rule r
        when
          e = ProposedEdit()
        then
          assert Note(event: e, why: "x")
        end
    """)
    assert "P0203" in codes(d)


def test_unknown_slot_suggests_a_fix():
    d = compile_src("""
        module guard
        use vocab.*
        rule r
        when
          e = ProposedEdit(pth: p)
        then
          assert Note(event: e, why: "x")
        end
    """)
    [diag] = [x for x in d if x.code == "P0301"]
    assert "path" in (diag.help or "")


def test_L0501_loop_lint():
    d = compile_src("""
        module procedure
        use vocab.*
        rule r
        when
          ph = Phase(proc: "test_failure", step: s)
        then
          modify ph(step: "fix")
        end
    """)
    assert "L0501" in codes(d, "warning")


FRONTIER = """
    module search
    template Var: state, input { v: int; b: int }
    template Assign: state { v: int }
    template Open: state { b: int }
    template Frontier: state { b: int }
    template Picked: state, output { v: int }

    rule open_block{band}
    when
      Var(v: v, b: b)
      not Assign(v: v)
    then
      assert Open(b: b)
    end

    rule frontier{band}
    when
      Open(b: b)
      not Open(b: < b)
    then
      assert Frontier(b: b)
    end

    rule decide
    when
      Frontier(b: b)
      Var(v: v, b: b)
      not Assign(v: v)
    then
      assert Assign(v: v) keep
      assert Picked(v: v) keep
    end
"""


def test_L0504_acting_on_a_derived_fact_that_can_be_wrong():
    """The QBF searcher's bug: `frontier` derives Frontier(1) from the absence of Open(0)
    before `open_block` has derived it, and `decide` (same band) acts on it."""
    d = compile_src(FRONTIER.replace("{band}", ""))
    [w] = [x for x in d if x.code == "L0504"]
    assert "decide can act on Frontier while it is wrong" in w.message
    assert "open_block" in w.message
    d = compile_src(FRONTIER.replace("{band}", "\n      salience sense"))
    assert "L0504" not in codes(d)


ABSENCE = """
    module desk
    template Request: state, input { id: str }
    template Approved: state { id: str }
    template Refused: state, output { id: str }

    rule approve
    when
      Request(id: r)
    then
      assert Approved(id: r)
    end

    rule refuse{band}
    when
      Request(id: r)
      not Approved(id: r)
    then
      assert Refused(id: r){keep}
    end
"""


def test_L0504_acting_on_the_absence_of_a_derived_fact():
    d = compile_src(ABSENCE.replace("{band}", "").replace("{keep}", " keep"))
    [w] = [x for x in d if x.code == "L0504"]
    assert "refuse can act on the absence of Approved before it is derived" in w.message
    # fine when the reader is below the deriving rule, or is itself a derivation
    d = compile_src(ABSENCE.replace("{band}", "\n      salience cleanup").replace("{keep}", " keep"))
    assert "L0504" not in codes(d)
    d = compile_src(ABSENCE.replace("{band}", "").replace("{keep}", ""))
    assert "L0504" not in codes(d)


def test_L0504_positive_match_of_a_fact_derived_from_inputs_is_fine():
    """The tutorial's library: `offer` matches OnShelf, which `on_shelf` derives only from
    inputs, so OnShelf is never present when it should not be."""
    d = compile_src("""
        module loans
        template Book: state, input { isbn: str }
        template Loan: state, input { isbn: str }
        template OnShelf: state { isbn: str }
        template Offer: state, output { isbn: str }
        rule on_shelf
        when
          Book(isbn: b)
          not Loan(isbn: b)
        then
          assert OnShelf(isbn: b)
        end
        rule offer
        when
          OnShelf(isbn: b)
        then
          assert Offer(isbn: b) keep
        end
    """)
    assert "L0504" not in codes(d)


def test_L0301_keep_on_decision():
    d = compile_src("""
        module guard
        use vocab.*
        rule r
        when
          e = ProposedEdit()
        then
          assert Deny(event: e, rule: "R", why: "x") keep
        end
    """)
    assert "L0301" in codes(d, "warning")


def test_parse_error_has_a_span():
    with pytest.raises(PredError) as e:
        parse_file("bad.pred", "rule r\nwhen\n  ProposedEdit(\nthen\nend\n")
    assert e.value.diag.code == "P0106"
    assert e.value.diag.span.line == 4
    assert "line 3" in e.value.diag.help
