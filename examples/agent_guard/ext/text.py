"""Heuristic: is a commit subject in the imperative mood? (known to be imperfect)"""
from predicate.ffi import pure_pred

_NOT_IMPERATIVE_ENDINGS = ("ed", "ing", "es")


@pure_pred
def p_subject_imperative(subject):
    words = subject.split()
    if not words:
        return False
    first = words[0].lower()
    if first in ("fix", "add", "use", "make", "keep", "bump", "update", "remove", "rename", "move"):
        return True
    return not first.endswith(_NOT_IMPERATIVE_ENDINGS)
