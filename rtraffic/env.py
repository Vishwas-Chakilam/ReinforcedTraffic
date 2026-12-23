"""The junction as a Gymnasium environment, for trying your own algorithm.

    pip install gymnasium
    from rtraffic.env import JunctionEnv
    env = JunctionEnv()
    obs, info = env.reset(seed=10_001)
    obs, reward, terminated, truncated, info = env.step(info["action_mask"].argmax())

Unlike the 2025 version, both spaces are fixed before a model is built. An action is a stage. If the
chosen stage is not legal yet, the junction does what is legal and ``info["overridden"]`` is True.
Each step lasts until the next moment a decision is allowed, so ``info["elapsed_s"]`` varies. One
process can run one environment at a time, because libsumo holds a single simulation.
"""

from __future__ import annotations

import gymnasium as gym
import numpy as np

from .dqn import features
from .scenario import Scenario
from .signals import Timing
from .sim import Simulation
from .site import get_site
from .train import COST_SCALE, TRAIN_SEEDS, training_scenario


class JunctionEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, scenario: Scenario | None = None, timing: Timing | None = None):
        """Without a scenario, every reset draws a new one from the training distribution."""
        self.scenario, self.timing = scenario, timing or Timing()
        site = get_site(scenario.site if scenario else "hitech")
        if len(site.junctions) != 1:
            raise ValueError("JunctionEnv controls one junction. Use the hitech site.")
        junction = site.junctions[0]
        self.action_space = gym.spaces.Discrete(len(junction.stages))
        size = len(junction.approaches) * 6 + len(junction.stages) + 1
        self.observation_space = gym.spaces.Box(0.0, np.inf, (size,), np.float32)
        self.loop = None

    def _show(self, decision):
        self.decision = decision
        mask = np.zeros(self.action_space.n, np.int8)
        mask[decision.legal] = 1
        return features(decision.view), {"action_mask": mask, "time": decision.view.time, "elapsed_s": decision.elapsed}

    def reset(self, *, seed: int | None = None, options=None):
        super().reset(seed=seed)
        self.close()
        # Seeds below TRAIN_SEEDS are kept for validation and testing.
        run_seed = seed if seed is not None else TRAIN_SEEDS + int(self.np_random.integers(1_000_000))
        self.sim = Simulation(self.scenario or training_scenario(run_seed), run_seed, self.timing)
        self.loop = self.sim.loop()
        return self._show(next(self.loop))

    def step(self, action):
        action, legal = int(action), self.decision.legal
        stage = action if action in legal else self.decision.view.stage if self.decision.view.stage in legal else legal[0]
        try:
            decision = self.loop.send((stage, "Gymnasium action"))
        except StopIteration:
            self.loop = None
            obs, info = self._show(self.decision)
            timed_out = self.sim.stop_reason == "time limit"
            info |= {"overridden": stage != action, "summary": self.sim.result("gymnasium").summary}
            return obs, -self.sim.trailing_cost["J"] * COST_SCALE, not timed_out, timed_out, info
        obs, info = self._show(decision)
        info["overridden"] = stage != action
        return obs, -decision.cost * COST_SCALE, False, False, info

    def close(self):
        if self.loop is not None:
            self.loop.close()
            self.loop = None
