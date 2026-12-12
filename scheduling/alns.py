"""Joint realization for one rolling dispatch horizon (paper section 2.4).

A visit can cover several operations in a single pass and reserve a support
vehicle. Machines can visit successive plots within the planning horizon.
Times and travel are in hours; material quantities use the inventory units.
"""
from dataclasses import dataclass
from functools import lru_cache
import math
import random


@dataclass(frozen=True)
class Visit:
    plot: int
    tasks: tuple
    machines: tuple
    duration: float
    travel: float = 0.0
    earliest: float = 0.0
    latest: float = math.inf
    due: float = math.inf
    demand: tuple = ()
    predecessors: tuple = ()  # ((plot, task), minimum finish-to-start lag)
    changed: int = 0
    previous_starts: tuple = ()


def realize(visits, inventory, now, completed=None, occupied=(), iterations=25_000,
            seed=0, weights=(1.0, 1.0, 1.0, 1.0), routes=None, energy=None):
    """Return (visit, start, finish) triples. Unselected work stays pending."""
    completed = dict(completed or {})
    occupied = set(occupied)
    visits = tuple(v for v in visits if v.tasks and v.machines
                   and math.isfinite(v.duration) and v.duration > 0
                   and math.isfinite(v.travel) and v.travel >= 0
                   and not occupied.intersection(v.machines)
                   and math.isfinite(v.earliest) and v.latest >= v.earliest and not math.isnan(v.due)
                   and len(set(v.tasks)) == len(v.tasks) and len(set(v.machines)) == len(v.machines)
                   and all(math.isfinite(lag) and lag >= 0 for _, lag in v.predecessors)
                   and all(math.isfinite(q) and q >= 0 for _, q in v.demand))
    if not visits:
        return []
    rng = random.Random(seed)

    @lru_cache(maxsize=2048)
    def decode(order):
        remaining = dict(inventory)
        finish = dict(completed)
        last = {}
        fuel = {m: values[2] for m, values in (energy or {}).items()}
        chosen = []
        pending = list(order)
        cost_travel = cost_late = cost_change = 0.0
        while pending:
            awaiting = []
            for idx in pending:
                v = visits[idx]
                keys = [(v.plot, t) for t in v.tasks]
                if any(k in finish for k in keys):
                    continue
                if any(k not in finish for k, _ in v.predecessors):
                    awaiting.append(idx)
                    continue
                legs = [(routes or {}).get((m, last.get(m, (None, now))[0], v.plot), v.travel)
                        for m in v.machines]
                if any(not math.isfinite(leg) or leg < 0 for leg in legs):
                    continue
                arrival = max(last.get(m, (None, now))[1] + leg for m, leg in zip(v.machines, legs))
                start = max(arrival, v.earliest,
                            max((finish[k] + lag for k, lag in v.predecessors), default=now))
                end = start + v.duration
                if end > v.latest or any(q > remaining.get(k, 0) for k, q in v.demand):
                    continue
                consumption = {m: energy[m][0] * v.duration + energy[m][1] * leg
                               for m, leg in zip(v.machines, legs) if m in fuel}
                if any(q > fuel[m] for m, q in consumption.items()):
                    continue
                for k, q in v.demand:
                    remaining[k] -= q
                for m, q in consumption.items():
                    fuel[m] -= q
                last.update(dict.fromkeys(v.machines, (v.plot, end)))
                finish.update(dict.fromkeys(keys, end))
                chosen.append((idx, start, end))
                cost_travel += sum(legs)
                cost_late += max(0.0, end - v.due)
                cost_change += v.changed + sum(abs(start - previous) > 1 / 60 for previous in v.previous_starts)
            if len(awaiting) == len(pending):
                break
            pending = awaiting
        makespan = max((end - now for _, _, end in chosen), default=0.0)
        cost = sum(w * x for w, x in zip(weights, (makespan, cost_travel, cost_late, cost_change)))
        return (len(completed) - len(finish), cost), tuple(chosen)

    # Search over priority lists. Decoding enforces feasibility on every repair.
    count = len(visits)
    all_ids = range(count)
    priority = lambda i: (-len(visits[i].tasks), visits[i].latest, visits[i].duration + visits[i].travel)
    current = tuple(sorted(all_ids, key=priority))
    best = current
    score, _ = decode(current)
    best_score = score
    temperature = max(score[1], 1e-9) * .05 / math.log(2)
    operator_weights = [1.0] * 4   # random/related removal x greedy/random insertion
    rewards, uses = [0.0] * 4, [0] * 4
    for step in range(1, iterations + 1):
        op = rng.choices(range(4), weights=operator_weights)[0]
        size = rng.randint(1, max(1, (count + 2) // 3))
        if op < 2:
            removed = rng.sample(current, size)
        else:
            anchor = visits[rng.choice(current)]
            removed = sorted(rng.sample(current, count), key=lambda i: (
                visits[i].plot != anchor.plot and not set(visits[i].machines).intersection(anchor.machines)
            ))[:size]
        removed_set = set(removed)
        trial = [i for i in current if i not in removed_set]
        if op % 2 == 0:
            for i in sorted(removed, key=priority):
                pos = next((j for j, k in enumerate(trial) if priority(i) <= priority(k)), len(trial))
                trial.insert(pos, i)
        else:
            for i in removed:
                trial.insert(rng.randrange(len(trial) + 1), i)
        trial = tuple(trial)
        new_score, _ = decode(trial)
        uses[op] += 1
        if new_score < best_score:
            best, best_score = trial, new_score
            rewards[op] += 5
        if new_score <= score or (new_score[0] == score[0] and
                rng.random() < math.exp((score[1] - new_score[1]) / temperature)):
            rewards[op] += 2 if new_score < score else 0.5
            current, score = trial, new_score
        temperature *= .99975
        if step % 100 == 0:
            operator_weights = [0.8 * w + 0.2 * max(0.1, r / max(n, 1))
                                for w, r, n in zip(operator_weights, rewards, uses)]
            rewards, uses = [0.0] * 4, [0] * 4
    return [(visits[i], start, end) for i, start, end in decode(best)[1]]
