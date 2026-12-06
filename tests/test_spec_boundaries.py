# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""Two boundaries the spec states and nothing else pinned.

Found by planting bugs in the engine and running the whole suite (see docs/testing.md): changing
`conf >= threshold` to `conf > threshold`, and `fullmatch` to `match` in the regex operators, both
left every test green.
"""
import pytest

from predicate.compiler import build, load_program
from predicate.runtime import ops
from predicate.runtime.testing import run_tests
from predicate.runtime.values import Regex


def _program(tmp_path, source, cal=None):
    root = tmp_path / "p"
    (root / "rules").mkdir(parents=True)
    (root / "cal").mkdir()
    (root / "predicate.toml").write_text('[project]\nname = "boundaries"\n')
    (root / "rules" / "t.pred").write_text(source)
    (root / "cal" / "j.json").write_text('{"threshold": 0.7}')
    path, _diags, proj = build(str(root))
    return load_program(path, proj.root)


# --- spec §10.3: `judged` matches when the confidence *meets* the threshold --------------------------
JUDGED = '''
module t

template Subject: event, input { name: str }
template Verdict: state, output { name: str }

judgment good_or_bad: choice[good, bad] {
  question    "Which?"
  state       { text: str }
  backend     "any"
  calibration "cal/j.json"
  abstain     ignore
  may_block   false
}

rule is_good
  salience advice
when
  Subject(name: n)
  judged good_or_bad(about: n) == good
then
  assert Verdict(name: n) keep
end

test "a confidence exactly at the threshold is judged" {
  given only { Subject(name: "a") }
  judge good_or_bad(about: "a") = good conf 0.7
  run
  expect Verdict(name: "a")
}

test "a confidence just under the threshold is not" {
  given only { Subject(name: "a") }
  judge good_or_bad(about: "a") = good conf 0.6999
  run
  expect no Verdict(name: "a")
}

test "a confidence over the threshold is" {
  given only { Subject(name: "a") }
  judge good_or_bad(about: "a") = good conf 0.9
  run
  expect Verdict(name: "a")
}
'''


def test_a_judgment_meets_its_threshold_at_equality(tmp_path):
    results = run_tests(_program(tmp_path, JUDGED), verbose=False)
    assert [r.test.name for r in results] and all(r.ok for r in results), [r.message for r in results if not r.ok]


# --- spec §3.5: regex literals have anchored full-match semantics --------------------------------------
@pytest.mark.parametrize("pattern,text,whole", [
    ("ab", "abc", False),          # a prefix is not a match
    ("bc", "abc", False),          # nor a suffix, nor a middle
    ("b", "abc", False),
    ("abc", "abc", True),
    ("a.c", "abc", True),
    ("ab|abc", "abc", True),
    ("", "", True),
    ("", "x", False),
])
def test_matches_is_a_full_match(pattern, text, whole):
    assert ops.matches(text, Regex(pattern)) is whole


def test_capture_needs_the_whole_text_to_match():
    rx = Regex("(?P<w>[a-z]+)-(?P<n>[0-9]+)")
    assert ops.capture(rx, "item-42", "n") == "42"
    with pytest.raises(Exception):                  # undefined, not a capture of the matching prefix
        ops.capture(rx, "item-42 and more", "n")


def test_a_pred_program_sees_the_same_anchoring(tmp_path):
    source = '''
module t

pred p_starts_ab(s: str) = s matches re"ab"
pred p_is_abc(s: str) = s matches re"abc"

test pred p_starts_ab {
  p_starts_ab("ab")
  not p_starts_ab("abc")
}

test pred p_is_abc {
  p_is_abc("abc")
  not p_is_abc("abcd")
  not p_is_abc("xabc")
}
'''
    results = run_tests(_program(tmp_path, source), verbose=False)
    assert len(results) == 2 and all(r.ok for r in results), [r.message for r in results if not r.ok]
