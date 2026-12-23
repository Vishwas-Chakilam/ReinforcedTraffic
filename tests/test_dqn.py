import numpy as np
import pytest

from rtraffic.dqn import Learner, Net, Policy, features, load, save
from rtraffic.scenario import Scenario
from rtraffic.sim import ApproachView, Decision, View, run
from rtraffic.site import HITECH
from rtraffic.train import collect, train, training_scenario

J = HITECH.junctions[0]
SIZES = (31, 16, 16, 6)


def view(stage=0, **queued):
    return View(100, J, stage, {a: ApproachView(queued=queued.get(a, 0), moving=1) for a in J.approaches}, 0)


def test_gradient_matches_finite_differences():
    rng = np.random.default_rng(0)
    net = Net((5, 7, 7, 3), 1, np.float64)
    x, w = rng.standard_normal((4, 5)), rng.standard_normal((4, 3))
    grads = net.grad(net.forward(x, keep=True)[1], w)
    for p, g in zip(net.params, grads):
        for i in np.ndindex(p.shape):
            old = p[i]
            p[i] = old + 1e-6
            up = (net.forward(x) * w).sum()
            p[i] = old - 1e-6
            down = (net.forward(x) * w).sum()
            p[i] = old
            assert g[i] == pytest.approx((up - down) / 2e-6, abs=1e-6)


def test_learner_finds_the_better_action_and_ignores_illegal_ones():
    """Action 1 pays 1. Action 2 looks better in the next state, but is never legal there."""
    rng = np.random.default_rng(0)
    learner = Learner(2, 3, hidden=16, lr=3e-3)
    x = rng.standard_normal((256, 2)).astype(np.float32)
    action = rng.integers(0, 2, 256)
    batch = {"state": x, "action": action, "reward": (action == 1).astype(np.float32),
             "discount": np.full(256, 0.5, np.float32), "next": x, "next_legal": np.tile([True, True, False], (256, 1))}
    for _ in range(3000):
        learner.update(batch, follow=0.02)
    q = learner.net.forward(x)
    assert q[:, 1].mean() == pytest.approx(2.0, abs=0.1)  # 1 + 0.5 + 0.25 + ...
    assert q[:, 0].mean() == pytest.approx(1.0, abs=0.1)


def test_policy_only_picks_legal_stages():
    policy = Policy(Net(SIZES, 3))
    for legal in ([0], [2, 4], [0, 1, 2, 3, 4, 5]):
        assert policy.decide(Decision(view(SE=9), legal, 0, 5))[0] in legal


def test_features_have_the_size_the_network_expects():
    x = features(view(stage=2, NE=20))
    assert x.shape == (31,) and x[0] == 1.0 and list(x[24:30]) == [0, 0, 1, 0, 0, 0]


def test_training_traffic_is_milder_than_the_test_patterns():
    for seed in range(300):
        s = training_scenario(seed)
        weights = list(s.shares.values())
        assert max(weights) / min(weights) < 3 and s.right_turns < 0.5 and s.surge_factor < 3


def test_transitions_are_well_formed():
    net = Net((31, 96, 96, 6))
    data = collect((net.params, net.sizes, 10_001, 0.5, "hitech", 0.985, 4, 3))["data"]
    rows = np.arange(len(data["action"]))
    assert len(rows) > 20 and (data["reward"] <= 0).all()
    assert ((0 <= data["discount"]) & (data["discount"] < 1)).all()
    assert data["next_legal"].any(1).all()
    assert len(set(data["action"])) > 1


def test_train_save_reload_resume(tmp_path):
    path = tmp_path / "p.npz"
    quiet = lambda *a: None
    first = train(path, episodes=2, workers=1, validation_runs=1, minutes=2, say=quiet)
    assert path.exists() and first["decisions"] > 0
    learner, meta = load(path)
    small = Scenario(name="small", volume=1500, minutes=2, clearance_minutes=5)
    a = run(Policy(learner.policy_net()), small, 1)
    b = run(Policy.from_file(path), small, 1)
    assert a.summary["mean_delay_s"] == b.summary["mean_delay_s"] and a.decisions == b.decisions
    again = train(path, episodes=2, workers=1, validation_runs=1, minutes=2, resume=path, say=quiet)
    assert again["episodes"] == 4 and len(again["curve"]) == 2


def test_checkpoints_survive_a_round_trip_with_optimiser_state(tmp_path):
    learner = Learner(31, 6)
    learner.adam.t, learner.updates = 7, 7
    learner.adam.m[0] += 1
    save(tmp_path / "c.npz", learner, {"site": "hitech"})
    back, meta = load(tmp_path / "c.npz")
    assert back.adam.t == 7 and meta["site"] == "hitech"
    for p, q in zip(learner.net.params + learner.adam.m, back.net.params + back.adam.m):
        assert np.array_equal(p, q)


def test_a_run_too_short_to_learn_says_so_and_still_leaves_a_policy(tmp_path):
    said = []
    first, second = tmp_path / "a.npz", tmp_path / "b.npz"
    train(first, episodes=1, workers=1, validation_runs=1, minutes=2, say=said.append)
    assert "Nothing was learned" in said[-1]
    train(second, episodes=1, workers=1, validation_runs=1, minutes=2, resume=first, say=lambda *_: None)
    assert second.exists()
