"""A small Double DQN in NumPy: readable end to end, and it needs no GPU or deep-learning framework."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .controllers import Controller
from .sim import Decision, View

PER_APPROACH = ("queued", "moving", "longest_wait", "lane_queue", "green", "age")
FEATURE_VERSION = 1  # raise this whenever features() changes, so old checkpoints are refused


def features(view: View) -> np.ndarray:
    """Turn what the controller sees into numbers of roughly unit size."""
    out = []
    for a in view.junction.approaches:
        v = view.approaches[a]
        out += [v.queued / 20, v.moving / 20, min(v.longest_wait, 180) / 60, v.lane_queue / 10,
                float(v.green), min(v.age, 120) / 60]
    out += [float(i == view.stage) for i in range(len(view.junction.stages))]
    out.append(view.box / 10)
    return np.array(out, dtype=np.float32)


class Net:
    """Two hidden ReLU layers. ``grad`` is written out by hand and checked in the tests."""

    def __init__(self, sizes: tuple[int, ...], seed: int = 0, dtype=np.float32):
        rng = np.random.default_rng(seed)
        self.sizes, self.params = tuple(sizes), []
        for n_in, n_out in zip(sizes, sizes[1:]):
            self.params += [(rng.standard_normal((n_in, n_out)) * np.sqrt(2 / n_in)).astype(dtype), np.zeros(n_out, dtype)]
        self.params[-2] *= 0.1  # start with small, similar values for every stage

    def forward(self, x: np.ndarray, keep: bool = False):
        cache, last = [x], len(self.params) - 2
        for i in range(0, len(self.params), 2):
            x = x @ self.params[i] + self.params[i + 1]
            if i < last:
                x = np.maximum(x, 0)
                cache.append(x)
        return (x, cache) if keep else x

    def grad(self, cache: list, d_out: np.ndarray) -> list:
        """Gradients of a scalar loss, given its derivative with respect to the outputs."""
        grads = [None] * len(self.params)
        for i in range(len(self.params) - 2, -1, -2):
            x = cache[i // 2]
            grads[i], grads[i + 1] = x.T @ d_out, d_out.sum(0)
            if i:
                d_out = (d_out @ self.params[i].T) * (x > 0)
        return grads


class Adam:
    def __init__(self, params: list, lr: float):
        self.lr, self.t = lr, 0
        self.m = [np.zeros_like(p) for p in params]
        self.v = [np.zeros_like(p) for p in params]

    def step(self, params: list, grads: list, clip: float = 10.0) -> None:
        norm = np.sqrt(sum(float((g * g).sum()) for g in grads))
        scale = min(1.0, clip / (norm + 1e-8))
        self.t += 1
        rate = self.lr * np.sqrt(1 - 0.999**self.t) / (1 - 0.9**self.t)
        for p, g, m, v in zip(params, grads, self.m, self.v):
            g = g * scale
            m += 0.1 * (g - m)
            v += 0.001 * (g * g - v)
            p -= rate * m / (np.sqrt(v) + 1e-8)


class Learner:
    """Performs one Double-DQN update at a time.

    ``net`` learns from every batch and is jumpy. ``target`` follows it slowly, so it is an average
    of recent weights. The target values future states, and it is also the policy that gets used.
    """

    def __init__(self, n_in: int, n_out: int, hidden: int = 96, lr: float = 5e-4, seed: int = 0):
        self.net = Net((n_in, hidden, hidden, n_out), seed)
        self.target = [p.copy() for p in self.net.params]
        self.adam = Adam(self.net.params, lr)
        self.updates = 0

    def update(self, batch: dict, follow: float = 0.002) -> float:
        rows = np.arange(len(batch["action"]))
        # Double DQN: the online network picks the next stage, the target network values it.
        online_next = self.net.forward(batch["next"])
        online_next[~batch["next_legal"]] = -np.inf
        choice = online_next.argmax(1)
        mine, self.net.params = self.net.params, self.target
        value_next = self.net.forward(batch["next"])[rows, choice]
        self.net.params = mine
        goal = batch["reward"] + batch["discount"] * value_next

        q, cache = self.net.forward(batch["state"], keep=True)
        error = q[rows, batch["action"]] - goal
        d_out = np.zeros_like(q)
        d_out[rows, batch["action"]] = np.clip(error, -1, 1) / len(rows)  # Huber loss
        self.adam.step(self.net.params, self.net.grad(cache, d_out))
        self.updates += 1
        for slow, fast in zip(self.target, self.net.params):
            slow += follow * (fast - slow)
        return float(np.abs(error).mean())

    def policy_net(self) -> Net:
        net = Net(self.net.sizes)
        net.params = [p.copy() for p in self.target]
        return net


def save(path: Path, learner: Learner, meta: dict) -> None:
    """Weights, optimiser state and a plain-text record of how they were made, in one file."""
    arrays = {f"p{i}": p for i, p in enumerate(learner.net.params)}
    arrays |= {f"t{i}": p for i, p in enumerate(learner.target)}
    arrays |= {f"m{i}": p for i, p in enumerate(learner.adam.m)}
    arrays |= {f"v{i}": p for i, p in enumerate(learner.adam.v)}
    meta = {**meta, "sizes": list(learner.net.sizes), "updates": learner.updates, "adam_t": learner.adam.t,
            "lr": learner.adam.lr, "feature_version": FEATURE_VERSION}
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, meta=np.array(json.dumps(meta)), **arrays)


def load(path: Path) -> tuple[Learner, dict]:
    with np.load(path, allow_pickle=False) as data:
        meta = json.loads(str(data["meta"]))
        if meta["feature_version"] != FEATURE_VERSION:
            raise ValueError(f"{path} was trained on an older observation layout. Retrain it.")
        sizes = meta["sizes"]
        learner = Learner(sizes[0], sizes[-1], sizes[1], meta["lr"])
        n = len(learner.net.params)
        learner.net.params = [data[f"p{i}"] for i in range(n)]
        learner.target = [data[f"t{i}"] for i in range(n)]
        learner.adam.m = [data[f"m{i}"] for i in range(n)]
        learner.adam.v = [data[f"v{i}"] for i in range(n)]
        learner.adam.t, learner.updates = meta["adam_t"], meta["updates"]
    return learner, meta


class Policy(Controller):
    """Runs a trained network. It estimates the future delay after each legal stage and picks the least."""

    name = "dqn"
    title = "Trained policy (DQN)"

    def __init__(self, net: Net, source: str = "in memory", meta: dict | None = None, explain: bool = True):
        self.net, self.source, self.meta, self.explain = net, source, meta or {}, explain

    @classmethod
    def from_file(cls, path: str | Path, explain: bool = True) -> "Policy":
        learner, meta = load(Path(path))
        return cls(learner.policy_net(), Path(path).name, meta, explain)

    def details(self) -> dict:
        return {"checkpoint": self.source, "trained_decisions": self.meta.get("decisions"), "updates": self.meta.get("updates")}

    def choose(self, x: np.ndarray, legal: list[int]) -> tuple[int, np.ndarray]:
        q = self.net.forward(x[None])[0]
        return max(legal, key=lambda s: q[s]), q

    def decide(self, d: Decision) -> tuple[int, str]:
        x = features(d.view)
        if len(x) != self.net.sizes[0]:
            raise ValueError("This checkpoint was trained for a different junction layout")
        stage, q = self.choose(x, d.legal)
        if stage == d.view.stage or not self.explain:
            return stage, "Staying has the lowest expected delay"
        stages = d.view.junction.stages
        return stage, f"Expects least delay from {stages[stage].name}. {self._because(d, x, stage)}"

    def _because(self, d: Decision, x: np.ndarray, stage: int) -> str:
        """Empty one approach at a time and see whether the choice would have changed."""
        width = len(PER_APPROACH)
        for i, a in sorted(enumerate(d.view.junction.approaches), key=lambda p: -d.view.approaches[p[1]].queued):
            seen = d.view.approaches[a]
            if not seen.count:
                continue
            other = x.copy()
            other[i * width:i * width + 4] = 0
            instead, _ = self.choose(other, d.legal)
            if instead != stage:
                return (f"The {seen.queued} queued and {seen.moving} arriving on {a} decided it: "
                        f"without them it picks {d.view.junction.stages[instead].name}")
        return "No single approach decided it"
