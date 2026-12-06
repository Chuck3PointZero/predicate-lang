"""QBF tools independent of the .pred agents: QDIMACS I/O, a brute-force expansion
evaluator, a proof checker for the agents' certificates, and instance generators.

Nothing here is used by the agents to solve. It is the yardstick they are measured with.

Literals are DIMACS integers. A prefix is a list of (quantifier, [vars]) with quantifier
'e' or 'a'; adjacent blocks with the same quantifier are merged, and free variables
become an outermost existential block (the QDIMACS convention).
"""
from __future__ import annotations

import random
from dataclasses import dataclass


# ---------------------------------------------------------------- formulas

@dataclass
class QBF:
    nvars: int
    prefix: list            # [(q, [vars])], merged, outermost first
    clauses: list           # [[lit]]

    def block_of(self):
        """var -> block index (0 = outermost)."""
        return {v: i for i, (_, vs) in enumerate(self.prefix) for v in vs}

    def quant_of(self):
        return {v: q for q, vs in self.prefix for v in vs}


def normalize(nvars, prefix, clauses) -> QBF:
    seen = {v for _, vs in prefix for v in vs}
    used = {abs(l) for c in clauses for l in c}
    free = sorted(v for v in used | set(range(1, nvars + 1)) if v not in seen and v in used)
    blocks = ([("e", free)] if free else []) + [(q, list(vs)) for q, vs in prefix if vs]
    merged = []
    for q, vs in blocks:
        if merged and merged[-1][0] == q:
            merged[-1][1].extend(vs)
        else:
            merged.append((q, list(vs)))
    cl = []
    for c in clauses:
        c = sorted(set(c), key=lambda l: (abs(l), l))
        if any(-l in c for l in c):
            continue                                # tautology: always true
        cl.append(c)
    return QBF(nvars, merged, cl)


def parse_qdimacs(text: str) -> QBF:
    nvars, prefix, clauses, cur = 0, [], [], []
    for line in text.splitlines():
        t = line.split()
        if not t or t[0] == "c":
            continue
        if t[0] == "p":
            nvars = int(t[2])
            continue
        if t[0] in ("e", "a"):
            prefix.append((t[0], [int(x) for x in t[1:] if x != "0"]))
            continue
        for x in t:
            x = int(x)
            if x == 0:
                clauses.append(cur)
                cur = []
            else:
                cur.append(x)
    return normalize(nvars, prefix, clauses)


def to_qdimacs(f: QBF, comment="") -> str:
    out = [f"c {comment}"] if comment else []
    out.append(f"p cnf {f.nvars} {len(f.clauses)}")
    out += [f"{q} {' '.join(map(str, vs))} 0" for q, vs in f.prefix]
    out += [" ".join(map(str, c)) + " 0" for c in f.clauses]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- brute force

def brute_force(f: QBF) -> bool:
    """Expand the prefix variable by variable, simplifying the matrix as we go."""
    order = [(q, v) for q, vs in f.prefix for v in vs]

    def simplify(clauses, lit):
        out = []
        for c in clauses:
            if lit in c:
                continue
            c2 = [l for l in c if l != -lit]
            if not c2:
                return None                         # a clause is false
            out.append(c2)
        return out

    def ev(i, clauses):
        if clauses is None:
            return False
        if not clauses:
            return True
        q, v = order[i]
        a = ev(i + 1, simplify(clauses, v))
        if q == "e" and a:
            return True
        if q == "a" and not a:
            return False
        return ev(i + 1, simplify(clauses, -v))

    return ev(0, [list(c) for c in f.clauses])


# ---------------------------------------------------------------- proof checking

class ProofError(Exception):
    pass


def parse_lits(s: str) -> list:
    return [int(x) for x in s.split()] if s.strip() else []


def reduce_lits(lits, kind, block, quant):
    """∀-reduction for clauses, ∃-reduction for cubes."""
    drop_q, keep_q = ("a", "e") if kind == "clause" else ("e", "a")
    keep_levels = [block[abs(l)] for l in lits if quant[abs(l)] == keep_q]
    top = max(keep_levels) if keep_levels else -1
    return sorted({l for l in lits if not (quant[abs(l)] == drop_q and block[abs(l)] > top)},
                  key=lambda l: (abs(l), l))


def check_proof(f: QBF, lemmas: dict, final_id: str) -> str:
    """Verify the derivation DAG behind lemmas[final_id] from scratch.

    lemmas: id -> (kind, lits_str, derivation_str). Returns "TRUE" or "FALSE".
    Raises ProofError with the first problem found.
    """
    block, quant = f.block_of(), f.quant_of()
    matrix = {f"m{i}": c for i, c in enumerate(f.clauses)}
    verified: dict[str, tuple[str, list]] = {}

    def get(ref, kind):
        if ref in matrix:
            if kind != "clause":
                raise ProofError(f"{ref}: a matrix clause used in a cube derivation")
            return matrix[ref]
        if ref not in verified:
            verify(ref)
        k, lits = verified[ref]
        if k != kind:
            raise ProofError(f"{ref} is a {k}, used as a {kind}")
        return lits

    def verify(lid):
        if lid not in lemmas:
            raise ProofError(f"unknown lemma {lid}")
        kind, lits_s, deriv = lemmas[lid]
        steps = deriv.split("|")
        start = steps[0]
        if start.startswith("model:"):
            if kind != "cube":
                raise ProofError(f"{lid}: a model start in a clause derivation")
            cube = [int(x) for x in start[6:].split(",") if x]
            if any(-l in cube for l in cube):
                raise ProofError(f"{lid}: model cube is contradictory")
            if any(abs(l) not in quant for l in cube):
                raise ProofError(f"{lid}: model cube mentions an unknown variable")
            cs = set(cube)
            for c in f.clauses:
                if not cs.intersection(c):
                    raise ProofError(f"{lid}: model cube misses clause {c}")
            x = cube
        else:
            x = list(get(start, kind))
        x = reduce_lits(x, kind, block, quant)
        for st in steps[1:]:
            ref, piv = st.rsplit("@", 1)
            piv = int(piv)
            other = get(ref, kind)
            pq = quant.get(piv)
            if kind == "clause" and pq != "e":
                raise ProofError(f"{lid}: resolution on non-existential {piv}")
            if kind == "cube" and pq != "a":
                raise ProofError(f"{lid}: consensus on non-universal {piv}")
            if piv in x and -piv in other:
                a, b = x, other
            elif -piv in x and piv in other:
                a, b = other, x
            else:
                raise ProofError(f"{lid}: pivot {piv} not complementary in step {st}")
            res = set(a) - {piv} | set(b) - {-piv}
            if any(-l in res for l in res):
                raise ProofError(f"{lid}: step {st} has a tautological resolvent")
            x = reduce_lits(res, kind, block, quant)
        claim = sorted(set(parse_lits(lits_s)), key=lambda l: (abs(l), l))
        if x != claim:
            raise ProofError(f"{lid}: derivation gives {x}, lemma claims {claim}")
        verified[lid] = (kind, x)

    verify(final_id)
    kind, lits = verified[final_id]
    if lits:
        raise ProofError(f"final lemma {final_id} is not empty: {lits}")
    return "FALSE" if kind == "clause" else "TRUE"


# ---------------------------------------------------------------- generators

def random_qbf(blocks, nclauses, k=3, min_e=2, seed=0) -> QBF:
    """Random prenex CNF: `blocks` is [(q, size)], outermost first. Each clause has k
    literals on distinct variables, at least `min_e` of them existential (Gent and
    Walsh's model A, which avoids trivially false clauses)."""
    rng = random.Random(seed)
    prefix, v = [], 1
    for q, size in blocks:
        prefix.append((q, list(range(v, v + size))))
        v += size
    nvars = v - 1
    ev = [x for q, vs in prefix if q == "e" for x in vs]
    allv = list(range(1, nvars + 1))
    clauses = []
    while len(clauses) < nclauses:
        vs = set(rng.sample(ev, min(min_e, len(ev))))
        while len(vs) < k:
            vs.add(rng.choice(allv))
        clauses.append([x if rng.random() < 0.5 else -x for x in vs])
    return normalize(nvars, prefix, clauses)


def kbkf(t: int) -> QBF:
    """Kleine Büning, Karpinski and Flögel (1995). FALSE; Q-resolution refutations are
    exponential in t."""
    v = iter(range(1, 10 ** 6))
    y0 = next(v)
    y, yp, x, z = {}, {}, {}, {}
    prefix = [("e", [y0])]
    for i in range(1, t + 1):
        y[i], yp[i] = next(v), next(v)
        x[i] = next(v)
        prefix += [("e", [y[i], yp[i]]), ("a", [x[i]])]
    for i in range(1, t + 1):
        z[i] = next(v)
    prefix.append(("e", [z[i] for i in range(1, t + 1)]))
    cl = [[-y0], [y0, -y[1], -yp[1]]]
    for i in range(1, t):
        cl += [[y[i], x[i], -y[i + 1], -yp[i + 1]], [yp[i], -x[i], -y[i + 1], -yp[i + 1]]]
    zs = [-z[i] for i in range(1, t + 1)]
    cl += [[y[t], x[t]] + zs, [yp[t], -x[t]] + zs]
    for i in range(1, t + 1):
        cl += [[x[i], z[i]], [-x[i], z[i]]]
    return normalize(z[t], prefix, cl)


def qparity(n: int) -> QBF:
    """∃x ∀z ∃t: t_n = x_1 ⊕ … ⊕ x_n and t_n ≠ z. FALSE; hard for Q-resolution."""
    xs = list(range(1, n + 1))
    zv = n + 1
    ts = list(range(n + 2, 2 * n + 2))
    cl = [[-xs[0], ts[0]], [xs[0], -ts[0]]]
    for i in range(1, n):
        a, b, c = ts[i - 1], xs[i], ts[i]           # c = a xor b
        cl += [[-a, -b, -c], [a, b, -c], [a, -b, c], [-a, b, c]]
    cl += [[zv, ts[-1]], [-zv, -ts[-1]]]
    return normalize(2 * n + 1, [("e", xs), ("a", [zv]), ("e", ts)], cl)


def equality(n: int) -> QBF:
    """Beyersdorff, Blinkhorn and Hinde's EQ: ∃x ∀u ∃t: (x_i ∨ u_i ∨ t_i),
    (¬x_i ∨ ¬u_i ∨ t_i), (¬t_1 ∨ … ∨ ¬t_n). FALSE; hard for Q-resolution."""
    xs, us, ts = (list(range(o * n + 1, o * n + n + 1)) for o in range(3))
    cl = []
    for i in range(n):
        cl += [[xs[i], us[i], ts[i]], [-xs[i], -us[i], ts[i]]]
    cl.append([-t for t in ts])
    return normalize(3 * n, [("e", xs), ("a", us), ("e", ts)], cl)


def negate(f: QBF) -> QBF:
    """¬Φ as prenex CNF: flip every quantifier and Tseitin-encode ¬φ (a DNF) with one new
    innermost existential variable per clause: g_C ↔ ¬C, plus (g_1 ∨ … ∨ g_m). The new
    variables are innermost and existential, so the result is equivalent to ¬Φ."""
    flip = {"e": "a", "a": "e"}
    prefix = [(flip[q], list(vs)) for q, vs in f.prefix]
    g0 = f.nvars
    gs = []
    cl = []
    for i, c in enumerate(f.clauses):
        g = g0 + i + 1
        gs.append(g)
        for l in c:                                 # g -> ¬l for each literal
            cl.append([-g, -l])
        cl.append([g] + list(c))                    # (all literals false) -> g
    cl.append(gs)
    prefix.append(("e", gs))
    return normalize(g0 + len(gs), prefix, cl)


def sanity_pair():
    """∀x ∃y.(x ∨ y)(¬x ∨ ¬y) is TRUE; ∃y ∀x. same matrix is FALSE."""
    m = [[1, 2], [-1, -2]]
    return (normalize(2, [("a", [1]), ("e", [2])], m),
            normalize(2, [("e", [2]), ("a", [1])], m))
