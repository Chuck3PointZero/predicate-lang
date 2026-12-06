"""Job-shop tools independent of the agents: instances, a schedule checker, lower bounds,
and an exact branch and bound for small instances. They are the yardstick the agents are
measured with; the agents never call them.

An instance has n jobs and m machines; every job visits every machine once, in its own
order. Operation o = j * m + k is the k-th operation of job j. A schedule is one sequence
of operations per machine; start times follow (semi-active: everything as early as the
job order and the machine sequences allow).
"""
from __future__ import annotations

import heapq
import random
import time
from dataclasses import dataclass


@dataclass
class Instance:
    name: str
    jobs: list            # jobs[j] = [(machine, duration), ...] in job order

    @property
    def n(self):
        return len(self.jobs)

    @property
    def m(self):
        return len(self.jobs[0])

    def machine(self, o):
        return self.jobs[o // self.m][o % self.m][0]

    def duration(self, o):
        return self.jobs[o // self.m][o % self.m][1]


def parse_orlib(name, text) -> Instance:
    """OR-Library format: a line `n m`, then one line per job of `machine duration` pairs."""
    rows = [list(map(int, line.split())) for line in text.strip().splitlines() if line.strip()
            and not line.lstrip().startswith("#")]
    n, m = rows[0]
    jobs = [[(r[2 * k], r[2 * k + 1]) for k in range(m)] for r in rows[1:1 + n]]
    return Instance(name, jobs)


def to_orlib(inst: Instance) -> str:
    lines = [f"{inst.n} {inst.m}"]
    lines += [" ".join(f"{mc} {d}" for mc, d in job) for job in inst.jobs]
    return "\n".join(lines) + "\n"


# Fisher and Thompson's 6x6 instance (1963); optimal makespan 55.
FT06 = parse_orlib("ft06", """
6 6
2 1 0 3 1 6 3 7 5 3 4 6
1 8 2 5 4 10 5 10 0 10 3 4
2 5 3 4 5 8 0 9 1 1 4 7
1 5 0 5 2 5 3 3 4 8 5 9
2 9 1 3 4 5 5 4 0 3 3 1
1 3 3 3 5 9 0 10 4 4 2 1
""")


def random_instance(n, m, seed, low=1, high=99) -> Instance:
    """Taillard's model: each job visits the machines in a random order, with durations
    drawn uniformly from [low, high]."""
    rng = random.Random(seed)
    jobs = []
    for _ in range(n):
        order = list(range(m))
        rng.shuffle(order)
        jobs.append([(mc, rng.randint(low, high)) for mc in order])
    return Instance(f"rand-{n}x{m}-s{seed}", jobs)


# ---------------------------------------------------------------- schedules

class InvalidSchedule(Exception):
    pass


def evaluate(inst: Instance, sequences) -> tuple[list[int], int]:
    """Start times of the semi-active schedule for `sequences` (machine -> list of ops),
    and its makespan. Raises InvalidSchedule if a sequence is not a permutation of its
    machine's operations or the sequences contradict the job orders (a cycle)."""
    n, m = inst.n, inst.m
    N = n * m
    for mc in range(m):
        want = sorted(o for o in range(N) if inst.machine(o) == mc)
        if sorted(sequences[mc]) != want:
            raise InvalidSchedule(f"machine {mc}: {sequences[mc]} is not a permutation of {want}")
    preds = [[] for _ in range(N)]
    for o in range(N):
        if o % m:
            preds[o].append(o - 1)
    for mc in range(m):
        seq = sequences[mc]
        for a, b in zip(seq, seq[1:]):
            preds[b].append(a)
    succs = [[] for _ in range(N)]
    for b in range(N):
        for a in preds[b]:
            succs[a].append(b)
    indeg = [len(p) for p in preds]
    ready = [o for o in range(N) if indeg[o] == 0]
    start = [0] * N
    seen = 0
    while ready:
        a = ready.pop()
        seen += 1
        for b in succs[a]:
            start[b] = max(start[b], start[a] + inst.duration(a))
            indeg[b] -= 1
            if indeg[b] == 0:
                ready.append(b)
    if seen != N:
        raise InvalidSchedule("the machine sequences and job orders form a cycle")
    return start, max(start[o] + inst.duration(o) for o in range(N))


def check(inst: Instance, sequences, claimed_makespan) -> int:
    """Validate a schedule from scratch and return its makespan; raise if invalid or if
    the claimed makespan is wrong."""
    start, cmax = evaluate(inst, sequences)
    m = inst.m
    for o in range(inst.n * m):                    # job order
        if o % m and start[o] < start[o - 1] + inst.duration(o - 1):
            raise InvalidSchedule(f"op {o} starts before its job predecessor ends")
    for mc in range(m):                            # no overlap on a machine
        seq = sorted(sequences[mc], key=lambda o: start[o])
        for a, b in zip(seq, seq[1:]):
            if start[b] < start[a] + inst.duration(a):
                raise InvalidSchedule(f"ops {a} and {b} overlap on machine {mc}")
    if cmax != claimed_makespan:
        raise InvalidSchedule(f"makespan is {cmax}, claimed {claimed_makespan}")
    return cmax


def trivial_lower_bound(inst: Instance) -> int:
    """max(longest job, busiest machine)."""
    jobs = max(sum(d for _, d in job) for job in inst.jobs)
    load = [0] * inst.m
    for job in inst.jobs:
        for mc, d in job:
            load[mc] += d
    return max(jobs, max(load))


# ---------------------------------------------------------------- exact

def optimum(inst: Instance, time_limit=60.0):
    """Exact makespan by depth-first branch and bound over active schedules (Giffler and
    Thompson's branching). Returns (makespan, proved): proved is False if the time limit
    stopped the search, in which case makespan is the best found."""
    n, m = inst.n, inst.m
    dur = [[d for _, d in job] for job in inst.jobs]
    mach = [[mc for mc, _ in job] for job in inst.jobs]
    rest_job = [[sum(dur[j][k:]) for k in range(m + 1)] for j in range(n)]
    best = [10 ** 9]
    deadline = time.monotonic() + time_limit
    timed_out = [False]

    def bound(nxt, job_ready, mach_ready):
        b = max(job_ready[j] + rest_job[j][nxt[j]] for j in range(n))
        rem = [0] * m
        first = [10 ** 9] * m
        for j in range(n):
            for k in range(nxt[j], m):
                mc = mach[j][k]
                rem[mc] += dur[j][k]
                first[mc] = min(first[mc], job_ready[j] + sum(dur[j][nxt[j]:k]))
        for mc in range(m):
            if rem[mc]:
                b = max(b, max(mach_ready[mc], first[mc]) + rem[mc])
        return b

    def dfs(nxt, job_ready, mach_ready):
        if time.monotonic() > deadline:
            timed_out[0] = True
            return
        if all(k == m for k in nxt):
            best[0] = min(best[0], max(job_ready))
            return
        if bound(nxt, job_ready, mach_ready) >= best[0]:
            return
        # Giffler-Thompson: the op with the earliest completion fixes the machine
        cands = [(max(job_ready[j], mach_ready[mach[j][nxt[j]]]) + dur[j][nxt[j]], j)
                 for j in range(n) if nxt[j] < m]
        cstar, jstar = min(cands)
        mc = mach[jstar][nxt[jstar]]
        conflict = [j for j in range(n) if nxt[j] < m and mach[j][nxt[j]] == mc
                    and max(job_ready[j], mach_ready[mc]) < cstar]
        conflict.sort(key=lambda j: max(job_ready[j], mach_ready[mc]) + dur[j][nxt[j]])
        for j in conflict:
            s = max(job_ready[j], mach_ready[mc])
            k = nxt[j]
            nxt[j] += 1
            old_j, old_m = job_ready[j], mach_ready[mc]
            job_ready[j] = mach_ready[mc] = s + dur[j][k]
            dfs(nxt, job_ready, mach_ready)
            nxt[j] -= 1
            job_ready[j], mach_ready[mc] = old_j, old_m

    best[0] = greedy_makespan(inst) + 1
    dfs([0] * n, [0] * n, [0] * m)
    return best[0], not timed_out[0]


def greedy_makespan(inst: Instance) -> int:
    """Giffler-Thompson with the shortest-processing-time rule: an upper bound."""
    n, m = inst.n, inst.m
    nxt, job_ready, mach_ready = [0] * n, [0] * n, [0] * m
    for _ in range(n * m):
        cands = [(max(job_ready[j], mach_ready[inst.jobs[j][nxt[j]][0]]) + inst.jobs[j][nxt[j]][1], j)
                 for j in range(n) if nxt[j] < m]
        cstar, jstar = min(cands)
        mc = inst.jobs[jstar][nxt[jstar]][0]
        conflict = [j for j in range(n) if nxt[j] < m and inst.jobs[j][nxt[j]][0] == mc
                    and max(job_ready[j], mach_ready[mc]) < cstar]
        j = min(conflict, key=lambda j: inst.jobs[j][nxt[j]][1])
        s = max(job_ready[j], mach_ready[mc])
        job_ready[j] = mach_ready[mc] = s + inst.jobs[j][nxt[j]][1]
        nxt[j] += 1
    return max(job_ready)
