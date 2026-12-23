import numpy as np
import pytest

pytest.importorskip("gymnasium")
from gymnasium.utils.env_checker import check_env

from rtraffic.env import JunctionEnv
from rtraffic.scenario import Scenario

TINY = Scenario(name="tiny", volume=1800, minutes=1, clearance_minutes=4)


def test_passes_gymnasiums_own_checker():
    env = JunctionEnv(TINY)
    check_env(env, skip_render_check=True)
    env.close()


def test_two_actions_lead_to_different_traffic():
    returns = []
    for want in (0, 1):
        env = JunctionEnv(TINY)
        obs, info = env.reset(seed=5)
        assert env.action_space.n == 6 and obs.shape == env.observation_space.shape
        total, done = 0.0, False
        while not done:
            obs, reward, terminated, truncated, info = env.step(want)
            total, done = total + reward, terminated or truncated
        assert info["summary"]["completed"] > 0
        returns.append(total)
    assert returns[0] != returns[1]


def test_an_illegal_action_is_overridden_not_obeyed():
    env = JunctionEnv(TINY)
    env.reset(seed=5)
    env.decision.legal = [0]
    info = env.step(3)[4]
    assert info["overridden"] and info["action_mask"].sum() >= 1
    env.close()
