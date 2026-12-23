"""Training. Workers simulate traffic with the current policy; this process learns from what they saw.

Three separate pools of demand keep the comparison honest:

* training    random scenarios, seeds from 10,000 up
* validation  random scenarios, seeds 900 to 999, used only to choose which checkpoint to keep
* test        the named presets and volume sweep, seeds 1 to 99, never seen before evaluation

The presets "one-sided", "surge" and "right-turners" are also more extreme than anything the
training sampler can produce.
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import numpy as np

from . import backend
from .controllers import Fixed, Pressure
from .dqn import Learner, Net, Policy, features, load, save
from .parallel import default_workers, pool
from .scenario import Scenario
from .signals import Timing
from .sim import Simulation, run

TRAIN_SEEDS = 10_000
VALIDATION_SEEDS = range(900, 1000)
# Large enough that light-traffic choices produce a visible error. The Huber loss caps errors at 1, so
# traffic jams cannot drown them out. An earlier run at 1/1000 fidgeted in light traffic for that reason.
COST_SCALE = 1 / 200


def training_scenario(seed: int, site: str = "hitech", minutes: float = 10) -> Scenario:
    """A random but ordinary day. Shares, turns and surges stay milder than the test presets."""
    from .site import get_site

    rng = random.Random(f"train/{seed}")
    approaches = get_site(site).approaches
    surge = rng.random() < 0.3
    return Scenario(
        name=f"train-{seed}", site=site, volume=rng.randrange(800, 3301, 50),
        shares={a: round(rng.uniform(0.6, 1.6), 2) for a in approaches},
        right_turns=round(rng.uniform(0.1, 0.4), 2),
        surge_approach=rng.choice(approaches) if surge else None,
        surge_factor=round(rng.uniform(1.3, 2.0), 1) if surge else 1.0,
        minutes=minutes, clearance_minutes=5,
    )


def collect(job: tuple) -> dict:
    """Play one episode with an epsilon-greedy policy and return its n-step transitions."""
    params, sizes, seed, epsilon, site, gamma, n_step, minutes = job
    net = Net(sizes)
    net.params = params
    rng = random.Random(f"explore/{seed}/{epsilon}")
    guide = Pressure(margin=0)
    sim = Simulation(training_scenario(seed, site, minutes), seed, Timing())
    # Each junction keeps its own chain of decisions. They share one network.
    chains: dict[str, list] = {}
    loop = sim.loop()
    try:
        d = next(loop)
        while True:
            chain = chains.setdefault(d.view.junction.id, [])
            x = features(d.view)
            if chain:
                chain[-1]["cost"], chain[-1]["dt"] = d.cost, d.elapsed
            if rng.random() < epsilon:
                # Half of all exploration follows the simple queue rule, so sensible traffic states are seen
                # early. The rest mostly holds, which gives realistic greens instead of constant flicker.
                if rng.random() < 0.5:
                    action = guide.decide(d)[0]
                else:
                    action = d.view.stage if d.view.stage in d.legal and rng.random() < 0.6 else rng.choice(d.legal)
            else:
                q = net.forward(x[None])[0]
                action = max(d.legal, key=lambda s: q[s])
            chain.append({"x": x, "legal": d.legal, "action": action, "cost": None, "dt": None})
            d = loop.send((action, ""))
    except StopIteration:
        pass
    drained = sim.stop_reason != "time limit"
    out = {k: [] for k in ("state", "action", "reward", "discount", "next", "next_legal")}
    for jid, chain in chains.items():
        if drained:
            chain[-1]["cost"], chain[-1]["dt"] = sim.trailing_cost[jid], 1
        else:
            chain[-1]["cost"] = None  # value beyond the time limit is unknown, so only bootstrap from here
        for i, step in enumerate(chain):
            reward, discount, j = 0.0, 1.0, i
            while j < len(chain) and j < i + n_step and chain[j]["cost"] is not None:
                reward -= discount * chain[j]["cost"] * COST_SCALE
                discount *= gamma ** chain[j]["dt"]
                j += 1
            if j == i:
                continue
            ended = j == len(chain)
            after = chain[-1] if ended else chain[j]
            mask = np.zeros(sizes[-1], bool)
            mask[after["legal"]] = True
            for key, value in zip(out, (step["x"], step["action"], reward, 0.0 if ended else discount, after["x"], mask)):
                out[key].append(value)
    rows = list(sim.vehicles.values())
    return {
        "data": {
            "state": np.array(out["state"], np.float32), "action": np.array(out["action"], np.int64),
            "reward": np.array(out["reward"], np.float32), "discount": np.array(out["discount"], np.float32),
            "next": np.array(out["next"], np.float32), "next_legal": np.array(out["next_legal"], bool),
        },
        "delay": sum(r["delay"] for r in rows) / max(1, len(rows)),
        "decisions": sum(len(c) for c in chains.values()),
    }


def score(job: tuple) -> float:
    """Mean delay of one controller on one random scenario."""
    kind, args, seed, site = job
    if kind == "dqn":
        net = Net(args[1])
        net.params = args[0]
        controller = Policy(net, explain=False)
    else:
        controller = {"fixed": Fixed, "pressure": Pressure}[kind](**args)
    return run(controller, training_scenario(seed, site), seed).summary["mean_delay_s"]


class Memory:
    def __init__(self, size: int):
        self.size, self.count, self.at, self.data = size, 0, 0, {}

    def add(self, batch: dict) -> None:
        for i in range(len(batch["action"])):
            for k, v in batch.items():
                if k not in self.data:
                    self.data[k] = np.zeros((self.size, *v.shape[1:]), v.dtype)
                self.data[k][self.at] = v[i]
            self.at = (self.at + 1) % self.size
            self.count = min(self.size, self.count + 1)

    def sample(self, rng, n: int) -> dict:
        rows = rng.integers(0, self.count, n)
        return {k: v[rows] for k, v in self.data.items()}


WARM_UP = 1000  # decisions collected before the first weight update


def train(out: Path, episodes: int = 600, site: str = "hitech", seed: int = 0, workers: int | None = None,
          resume: Path | None = None, validate_every: int = 60, validation_runs: int = 12,
          gamma: float = 0.985, n_step: int = 4, lr: float = 5e-4, batch: int = 128, minutes: float = 10,
          max_minutes: float | None = None, say=print) -> dict:
    """Train a policy, keep the checkpoint with the best validation delay, and return its record."""
    from .site import get_site

    workers = workers or default_workers()
    started = time.time()
    junction = get_site(site).junctions[0]
    n_in = len(junction.approaches) * 6 + len(junction.stages) + 1
    meta = {"site": site, "seed": seed, "episodes": 0, "decisions": 0, "curve": [], "best_validation_delay_s": None,
            "gamma": gamma, "n_step": n_step, "learning_rate": lr, "sumo_version": backend.sumo_version(), "wall_s": 0.0}
    learner = Learner(n_in, len(junction.stages), lr=lr, seed=seed)
    if resume:
        learner, old = load(resume)
        if old["site"] != site:
            raise ValueError(f"{resume} was trained on {old['site']}, not {site}")
        meta.update({k: old[k] for k in ("episodes", "decisions", "curve", "best_validation_delay_s", "best_at_episode", "wall_s", "seed")})
        say(f"Resuming {resume} after {meta['episodes']} episodes. The replay memory starts empty.")
        if Path(out).resolve() != Path(resume).resolve():
            save(out, learner, meta)  # so the starting policy is there even if nothing beats it
    before, start_episode = meta["wall_s"], meta["episodes"]
    rng = np.random.default_rng(seed + start_episode)
    memory = Memory(150_000)
    round_size = workers * 2
    recent: list[float] = []
    last_path = out.with_name(out.stem + "-last.npz")
    next_check = start_episode + validate_every
    with pool(workers) as p:
        while meta["episodes"] < start_episode + episodes:
            n = min(round_size, start_episode + episodes - meta["episodes"])
            jobs = []
            for i in range(n):
                k = meta["episodes"] + i
                # Explore a lot at first, then settle at 4%.
                epsilon = max(0.04, 1 - k / 200) if not resume else 0.04
                jobs.append((learner.net.params, learner.net.sizes, TRAIN_SEEDS + 100_000 * meta["seed"] + k, epsilon, site, gamma, n_step, minutes))
            fresh = 0
            for episode in p.imap(collect, jobs):
                memory.add(episode["data"])
                fresh += episode["decisions"]
                recent.append(episode["delay"])
            meta["episodes"] += n
            meta["decisions"] += fresh
            # Large steps early, small ones once the policy is worth keeping.
            learner.adam.lr = lr * max(0.1, 1 - (meta["episodes"] - start_episode) / episodes)
            if memory.count >= WARM_UP:
                for _ in range(fresh):
                    learner.update(memory.sample(rng, batch))
            finished = meta["episodes"] >= start_episode + episodes
            out_of_time = max_minutes is not None and time.time() - started > max_minutes * 60
            if meta["episodes"] >= next_check or finished or out_of_time:
                next_check += validate_every
                seeds = VALIDATION_SEEDS[:validation_runs]
                delay = float(np.mean(p.map(score, [("dqn", (learner.target, learner.net.sizes), s, site) for s in seeds])))
                meta["wall_s"] = round(before + time.time() - started, 1)
                meta["curve"].append({"episodes": meta["episodes"], "decisions": meta["decisions"],
                                      "validation_delay_s": round(delay, 2), "wall_s": meta["wall_s"]})
                best = meta["best_validation_delay_s"]
                improved = best is None or round(delay, 2) < best
                if improved:
                    meta["best_validation_delay_s"], meta["best_at_episode"] = round(delay, 2), meta["episodes"]
                    save(out, learner, meta)
                save(last_path, learner, meta)
                say(f"episode {meta['episodes']:>5}  decisions {meta['decisions']:>7}  training delay "
                    f"{np.mean(recent):6.1f} s  validation delay {delay:6.1f} s{'  (best so far)' if improved else ''}"
                    f"  {meta['wall_s'] / 60:.1f} min")
                recent = []
            if out_of_time:
                say("Time budget reached.")
                break
    if memory.count < WARM_UP:
        say(f"Nothing was learned: this run made {memory.count} decisions and learning starts after {WARM_UP:,}. Use more episodes.")
    out.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def tune(site: str = "hitech", scenarios: int = 8, workers: int | None = None, say=print) -> dict:
    """Pick settings for the simple controllers on training demand only, so the RL policy has fair opponents."""
    # A wider first pass (docs/evidence/tuning-first-pass.json) put the best greens near (15, 25)
    # and the best margin at 0, so this one looks closely around them.
    grid = {
        "fixed": [{"greens": g} for g in ((10, 15), (10, 20), (10, 25), (15, 20), (15, 25), (15, 30), (20, 25), (20, 35))],
        "pressure": [{"moving_weight": w, "margin": float(m)} for w in (0.5, 1.0) for m in (0, 2)],
    }
    jobs = [(kind, args, TRAIN_SEEDS + 5_000 + s, site) for kind, options in grid.items() for args in options for s in range(scenarios)]
    from .parallel import run_all

    delays = run_all(score, jobs, workers)
    table, at = {}, 0
    for kind, options in grid.items():
        rows = []
        for args in options:
            rows.append({**args, "mean_delay_s": round(float(np.mean(delays[at:at + scenarios])), 2)})
            at += scenarios
        table[kind] = sorted(rows, key=lambda r: r["mean_delay_s"])
        say(f"{kind}: best {table[kind][0]}")
    return {"site": site, "scenarios": scenarios, "seeds_from": TRAIN_SEEDS + 5_000, "results": table}
