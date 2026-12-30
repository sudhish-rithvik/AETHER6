"""The learned controllers. Training is tested only with the optional extra `rl`."""

import importlib.util

import numpy as np
import pytest

from backend.controllers.base import ControlLoop, execute, observation
from backend.rl.encoding import FEATURES, KINDS, Encoder, action_count
from backend.rl.policy import LearnedController, Policy
from backend.simulation.engine import SimulationEngine
from backend.tests.conftest import make_config

needs_rl = pytest.mark.skipif(
    not (importlib.util.find_spec("gymnasium") and importlib.util.find_spec("torch")),
    reason="extra `rl` is not installed",
)


def random_policy(seed=0, hidden=8):
    rng = np.random.default_rng(seed)
    f, k = len(FEATURES), len(KINDS)
    shapes = {"first": (hidden, f), "second": (hidden, 3 * hidden), "nothing": (1, hidden),
              "actions": (k, hidden)}  # fmt: skip
    weights = {f"{n}.weight": rng.normal(size=s) for n, s in shapes.items()}
    weights |= {f"{n}.bias": rng.normal(size=s[0]) for n, s in shapes.items()}
    return Policy(weights, "test")


def watched(config, seconds):
    engine, encoder = SimulationEngine(config), Encoder(config)
    while engine.time_s < seconds:
        sample = engine.step()
        if sample is not None:
            encoder.update(observation(sample))
    return engine, encoder


def test_every_offered_action_is_accepted_by_the_network():
    cut = {"type": "backhaul_degradation", "target": "BS-002", "time_s": 5, "duration_s": 50,
           "capacity_factor": 0.0}  # fmt: skip
    down = {"type": "bs_failure", "target": "BS-003", "time_s": 5, "duration_s": 50}
    asleep = {"type": "bs_sleep", "target": "BS-004", "time_s": 5, "duration_s": 50}
    engine, encoder = watched(make_config(events=[cut, down, asleep]), 20)
    view = encoder.view()
    assert np.isfinite(view.stations).all() and view.stations.shape == (7, len(FEATURES))
    offered = np.flatnonzero(view.mask)
    kinds = {KINDS[(i - 1) % len(KINDS)] for i in offered if i}
    assert {"sleep", "wake", "relay", "more_power", "move_all_devices"} <= kinds
    for index in offered:
        for action in encoder.actions(int(index)):
            execute(engine.clone(), action)
    failed = 1 + 2 * len(KINDS)
    assert not view.mask[failed : failed + 4].any()


def test_the_order_of_the_stations_does_not_matter():
    _, encoder = watched(make_config(), 10)
    policy, x, near = random_policy(), encoder.view().stations, encoder.neighbours()
    order = np.random.default_rng(1).permutation(len(x))
    a, b = policy.scores(x, near), policy.scores(x[order], near[order][:, order])
    assert b[0] == pytest.approx(a[0])
    assert b[1:].reshape(len(x), -1) == pytest.approx(a[1:].reshape(len(x), -1)[order])


def test_a_saved_policy_controls_a_run(tmp_path):
    random_policy().save(tmp_path / "test.npz")
    config = make_config(duration_s=60)
    controller = LearnedController(config, "test", Policy.load(tmp_path / "test.npz"))
    loop = ControlLoop(SimulationEngine(config), controller)
    while not loop.engine.finished:
        loop.step()
    assert loop.actions and all(a.outcome == "applied" for a in loop.actions)
    with pytest.raises(ValueError, match="train-rl"):
        Policy.load(tmp_path / "missing.npz")


def test_the_placeholder_does_nothing_and_says_what_it_is():
    from backend.controllers.variants import build
    from backend.experiments.report import LABELS

    config = make_config(duration_s=60)
    controller = build("placeholder", config)
    assert controller.policy.algorithm == "placeholder"
    loop = ControlLoop(SimulationEngine(config), controller)
    while not loop.engine.finished:
        loop.step()
    assert loop.actions == []
    assert "untrained" in LABELS["placeholder"]


@needs_rl
def test_environment_follows_the_gymnasium_rules():
    from gymnasium.utils.env_checker import check_env

    from backend.rl.env import NetworkEnv

    env = NetworkEnv(make_config(duration_s=200))
    check_env(env, skip_render_check=True)
    first, _ = env.reset(seed=3)
    assert first["mask"].shape == (action_count(7),)
    # Doing nothing is exactly as good as no control, whatever happens in the scenario
    assert [env.step(0)[1] for _ in range(5)] == [0.0] * 5
    louder = [1 + i * len(KINDS) + KINDS.index("more_power") for i in range(3)]
    rewards = []
    for _ in range(2):
        env.reset(seed=3)
        rewards.append([env.step(a)[1] for a in louder])
    assert rewards[0] == rewards[1] and all(rewards[0])


@needs_rl
@pytest.mark.parametrize("algorithm", ["ppo", "dqn"])
def test_training_gives_a_usable_policy(tmp_path, algorithm):
    import torch

    from backend.rl.train import Network, Settings, train

    config = make_config(duration_s=200)
    record = train(config, algorithm, Settings(steps=400, envs=2), tmp_path, quiet=True)
    policy = Policy.load(tmp_path / f"{algorithm}.npz")
    assert record["curve"] and policy.algorithm == algorithm
    x, near = np.random.default_rng(0).normal(size=(7, len(FEATURES))), np.eye(7)
    net = Network(near, 64)
    net.load_state_dict({"near": net.near} | {k: torch.as_tensor(v) for k, v in policy.w.items()})
    same = net(torch.as_tensor(x, dtype=torch.float32)).detach().numpy()
    assert policy.scores(x, near) == pytest.approx(same, abs=1e-4)
