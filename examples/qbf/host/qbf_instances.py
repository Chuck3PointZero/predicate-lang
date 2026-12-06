"""Write the benchmark instances as QDIMACS files (deterministic: fixed seeds).

    small/       random 2QBF and 3QBF with at most 20 variables, plus the sanity pair:
                 every result here is checked against brute-force expansion
    scaling/     random QBF with 1 to 5 quantifier alternations (prefix ends with ∃)
    structured/  crafted families from the QBF proof-complexity literature (KBKF, QPARITY,
                 EQ) and their negations (TRUE), since QBFLIB is not reachable from this
                 environment

    python qbf_instances.py [outdir]
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import qbf_tools as T  # noqa: E402


def alternating(alt, n):
    """alt alternations: alt+1 blocks of (about) equal size, innermost existential."""
    nb = alt + 1
    sizes = [n // nb] * nb
    sizes[-1] += n - sum(sizes)
    return [("e" if (nb - 1 - i) % 2 == 0 else "a", sizes[i]) for i in range(nb)]


def small():
    out = {}
    t, f = T.sanity_pair()
    out["sanity-AE-true"], out["sanity-EA-false"] = t, f
    shapes = {"2qbf-AE": ([("a", 6), ("e", 10)], [26, 30, 34]),
              "2qbf-EA": ([("e", 8), ("a", 8)], [16, 20, 24]),
              "3qbf-EAE": ([("e", 6), ("a", 6), ("e", 8)], [40, 45, 50]),
              "3qbf-AEA": ([("a", 5), ("e", 7), ("a", 4)], [16, 20, 24])}
    for name, (blocks, ms) in shapes.items():
        for m in ms:
            for s in range(5):
                out[f"{name}-m{m}-s{s}"] = T.random_qbf(blocks, m, 3, 2, seed=1000 * m + s)
    return out


def scaling():
    """1 to 5 alternations. Sizes and clause ratios were chosen by a calibration run of the
    baseline so that each depth spans easy to beyond the baseline's reach: prefixes that
    start with ∀ (odd depths) only get hard around 150 to 250 variables, the others around
    80 to 120."""
    out = {}
    for alt in range(1, 6):
        sizes, ratios = ((150, 250), (1.2, 1.4)) if alt % 2 else ((80, 120), (1.6, 2.0))
        for n in sizes:
            for ratio in ratios:
                for s in range(3):
                    out[f"alt{alt}-n{n}-r{ratio}-s{s}"] = T.random_qbf(alternating(alt, n), int(ratio * n),
                                                                        3, 2, seed=7000 + 100 * alt + n + s)
    return out


def structured():
    """Each family from small to just past the baseline's reach (calibrated at 120 s)."""
    out = {}
    for t in range(2, 10):
        out[f"kbkf-{t}"] = T.kbkf(t)
    for t in range(2, 5):
        out[f"kbkf-{t}-neg"] = T.negate(T.kbkf(t))
    for n in range(2, 10):
        out[f"qparity-{n}"] = T.qparity(n)
    for n in range(2, 5):
        out[f"qparity-{n}-neg"] = T.negate(T.qparity(n))
    for n in range(2, 11):
        out[f"eq-{n}"] = T.equality(n)
    for n in range(2, 6):
        out[f"eq-{n}-neg"] = T.negate(T.equality(n))
    return out


SETS = {"small": small, "scaling": scaling, "structured": structured}


def write(outdir):
    for setname, make in SETS.items():
        d = os.path.join(outdir, setname)
        os.makedirs(d, exist_ok=True)
        for name, f in make().items():
            with open(os.path.join(d, name + ".qdimacs"), "w") as fh:
                fh.write(T.to_qdimacs(f, name))


if __name__ == "__main__":
    write(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "instances"))
