"""Which paths would a shell command write? A small, deliberately conservative parser."""
import shlex

from predicate.ffi import pure_fn

_WRITERS = {"cp": -1, "mv": -1, "tee": None, "touch": None}


@pure_fn
def paths_written_by(cmd):
    try:
        words = shlex.split(cmd)
    except ValueError:
        return []
    out, i = [], 0
    while i < len(words):
        w = words[i]
        if w in (">", ">>") and i + 1 < len(words):
            out.append(words[i + 1])
            i += 2
            continue
        if w.startswith(">") and len(w) > 1:
            out.append(w.lstrip(">"))
        i += 1
    segments, cur = [], []
    for w in words:
        if w in ("&&", "||", ";", "|"):
            segments.append(cur)
            cur = []
        else:
            cur.append(w)
    segments.append(cur)
    for seg in segments:
        if not seg:
            continue
        prog, args = seg[0], [a for a in seg[1:] if not a.startswith("-") and not a.startswith(">")]
        if prog == "sed" and "-i" in seg[1:]:
            out += args[1:]
        elif prog in ("cp", "mv") and args:
            out.append(args[-1])
        elif prog in ("tee", "touch"):
            out += args
    return [p for p in dict.fromkeys(out) if p not in ("/dev/null",)]
