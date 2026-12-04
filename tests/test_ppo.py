"""Tests for ppo.py on fake envs. No emulator needed.
Run: ~/venvs/nuzlockerl/bin/python -m pytest -q tests/test_ppo.py"""
import collections, json, os, sys, threading, types
import gymnasium as gym
import numpy as np
import pytest
import torch
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from pool import Batch
from ppo import (Agent, Collector, Config, ObsNorm, Rollout, Transition, _tally, episode_stats, evaluate, extra_bonus,
                 gae, latest_checkpoint, load_policy, ppo_update, reset_action, save_checkpoint, train, widen_checkpoint)


class BanditEnv(gym.Env):
    """Observation is a one-hot context. Reward is +1 for the action that matches it, else
    -1. Action 3 is always masked, and taking it raises. An episode is 5 steps."""
    observation_space = gym.spaces.Box(0, 1, (3,), np.float32)
    action_space = gym.spaces.Discrete(4)
    MASK = np.array([True, True, True, False])

    def _obs(self):
        self.context = int(self.np_random.integers(3))
        return np.eye(3, dtype=np.float32)[self.context]

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.t, self.correct = 0, 0
        return self._obs(), {"action_mask": self.MASK}

    def step(self, action):
        if not self.MASK[action]:
            raise ValueError(f"action {action} is masked")
        hit = action == self.context
        self.t, self.correct = self.t + 1, self.correct + hit
        info = {"action_mask": self.MASK, "state": "/states/bandit.state"}
        if self.t == 5:
            info["outcome"] = "WON" if self.correct == 5 else "LOST"
        return self._obs(), 1.0 if hit else -1.0, self.t == 5, False, info


BANDITS = [BanditEnv] * 4


def rows(run_dir):
    with open(os.path.join(run_dir, "metrics.jsonl")) as f:
        return [json.loads(line) for line in f]


def random_masks(n, n_actions, allowed):
    mask = torch.zeros(n, n_actions, dtype=torch.bool)
    mask[:, :allowed] = torch.rand(n, allowed) < 0.4
    mask[torch.arange(n), torch.randint(allowed, (n,))] = True
    return mask


def test_masking_never_samples_an_invalid_action():
    torch.manual_seed(0)
    agent = Agent(5, 9)
    with torch.no_grad():
        agent.actor[-1].bias[5:] = 30.0     # the policy badly wants actions 5-8
    obs, mask = torch.randn(4000, 5), random_masks(4000, 9, allowed=5)
    for _ in range(20):
        action, logp, _ = agent.act(obs, mask)
        assert mask.gather(1, action[:, None]).all()
        assert torch.isfinite(logp).all()
    forced = mask.sum(1) == 1
    assert forced.any() and (logp[forced] == 0).all()
    assert (action[forced] == mask[forced].float().argmax(1)).all()


def test_the_loss_gives_invalid_actions_no_probability_and_no_gradient():
    torch.manual_seed(1)
    agent = Agent(5, 9)
    obs, mask = torch.randn(256, 5), random_masks(256, 9, allowed=5)
    action, old_logp, _ = agent.act(obs, mask)
    logp, entropy, value = agent.evaluate(obs, mask, action)
    assert torch.allclose(logp, old_logp)
    assert (entropy <= mask.sum(1).log() + 1e-5).all() and (entropy[mask.sum(1) == 1] == 0).all()
    (-(logp * torch.randn(256)).mean() - entropy.mean() + value.pow(2).mean()).backward()
    grads = [p.grad for p in agent.parameters()]
    assert all(torch.isfinite(g).all() for g in grads)
    bias_grad = agent.actor[-1].bias.grad
    assert (bias_grad[5:] == 0).all() and (bias_grad[:5] != 0).all()


def test_the_ball_bonus_raises_the_balls_odds_only_where_it_can_be_thrown():
    """With no advantage and no plain entropy bonus, the ball bonus is the actor's only gradient:
    it raises the ball's odds where the ball is legal, and leaves the actor alone where it isn't."""
    def update(ball_legal, throw_adv=None):
        torch.manual_seed(2)
        agent = Agent(5, 10)
        with torch.no_grad():
            agent.actor[-1].bias[9] = -5.0                          # a policy that rarely throws
        obs, mask = torch.randn(256, 5), torch.ones(256, 10, dtype=torch.bool)
        mask[:, 9] = ball_legal
        with torch.no_grad():
            logp = agent.log_probs(obs, mask)
        zeros, action, advantage = torch.zeros(256), torch.zeros(256, dtype=torch.long), torch.zeros(256)
        if throw_adv is not None:                                   # four throws, with this advantage
            action[:4], advantage[:4] = 9, throw_adv
        data = {"obs": obs, "mask": mask, "action": action, "logp": logp.gather(1, action[:, None])[:, 0],
                "value": zeros, "advantage": advantage, "return": zeros, "bonus": zeros}
        actor = [p.clone() for p in agent.actor.parameters()]
        cfg = Config(ent_coef=0.0, ball_ent_coef=0.5, ball_action=9)
        out = ppo_update(agent, torch.optim.Adam(agent.parameters(), lr=1e-2), data, cfg)
        with torch.no_grad():
            after = agent.log_probs(obs, mask)[ball_legal, 9].exp().mean().item() if ball_legal.any() else None
        return out, actor, agent, after

    half = torch.arange(256) < 128
    out, _, _, after = update(half)
    assert out["ball_chances"] == 128 and 0 < out["ball_prob"] < 0.01 and after > 2 * out["ball_prob"]
    assert out["ball_throws"] == 0 and out["ball_adv"] is None
    for sign in (1.0, -1.0):                                        # the throws' advantage, as the update weighs it
        out, *_ = update(half, throw_adv=sign)
        assert out["ball_throws"] == 4 and out["ball_adv"] * sign > 0
    out, actor, agent, _ = update(torch.zeros(256, dtype=torch.bool))
    assert out["ball_chances"] == 0 and out["ball_prob"] is None
    assert all(torch.equal(a, b) for a, b in zip(actor, agent.actor.parameters()))


def test_the_extra_bonus_raises_entropy_only_where_it_is_kept():
    """With no advantage and no plain entropy bonus, a decision's extra bonus (data["bonus"]) is
    the actor's only gradient: it spreads a sure policy where it is kept, and nowhere else."""
    obs, mask = torch.randn(256, 5), torch.ones(256, 4, dtype=torch.bool)
    zeros, action = torch.zeros(256), torch.zeros(256, dtype=torch.long)
    kept = torch.arange(256) < 128

    def update(bonus):
        torch.manual_seed(2)
        agent = Agent(5, 4)
        with torch.no_grad():
            agent.actor[-1].bias[0] = 5.0                           # a policy that nearly always picks 0
            logp = agent.log_probs(obs, mask)
        actor = [p.clone() for p in agent.actor.parameters()]
        data = {"obs": obs, "mask": mask, "action": action, "logp": logp[:, 0], "value": zeros,
                "advantage": zeros, "return": zeros, "bonus": bonus}
        ppo_update(agent, torch.optim.Adam(agent.parameters(), lr=1e-2), data, Config(ent_coef=0.0))
        with torch.no_grad():
            after = agent.log_probs(obs, mask)
        entropy = lambda lp: -(lp.exp() * lp).sum(1)[kept].mean().item()
        return entropy(logp), entropy(after), actor, agent

    before, after, _, _ = update(torch.where(kept, 0.5, 0.0))
    assert after > before
    _, _, actor, agent = update(zeros)
    assert all(torch.equal(a, b) for a, b in zip(actor, agent.actor.parameters()))


def test_lead_choices_and_first_turns_with_a_switch_keep_their_extra_bonus():
    """§75: the Collector keeps each decision's extra entropy bonus with it: lead_ent_coef at a
    lead choice, switch_ent_coef at a battle's first decision where a switch is legal."""
    cfg = Config(lead_ent_coef=0.25, switch_ent_coef=0.5, switch_actions=(1,))
    can, cannot = np.array([True, True, False]), np.array([True, False, False])
    first = {"decision": "battle", "turn": 0, "forced_switch": False}
    assert extra_bonus({"decision": "lead"}, can, cfg) == 0.25
    assert extra_bonus(first, can, cfg) == 0.5
    assert extra_bonus(first, cannot, cfg) == 0.0                   # no switch to make
    assert extra_bonus(first | {"turn": 1}, can, cfg) == 0.0       # past the first turn
    assert extra_bonus(first | {"forced_switch": True}, can, cfg) == 0.0
    assert extra_bonus({"decision": "pc"}, can, cfg) == 0.0
    assert extra_bonus({"decision": "lead"}, can, None) == 0.0     # a Collector with no Config

    collector, rollout = Collector(Agent(2, 3), ObsNorm(2), cfg=cfg), Rollout()
    lead = batch([0, 1], [[1, 2], [3, 4]])
    lead.infos = [{"action_mask": can, "decision": "lead"}, {"action_mask": can, "decision": "battle", "turn": 1}]
    collector.act(lead, rollout, [])
    collector.act(batch([0, 1], [[5, 6], [7, 8]]), rollout, [])
    assert rollout.tensors(gamma=0.9, lam=0.95)["bonus"].tolist() == [0.25, 0.0]


def test_gae_matches_a_hand_computed_example():
    # gamma 0.5, lambda 0.5, so the trace decays by 0.25 per step.
    # d2 = 1 + 0.5*4 - 3 = 0      A2 = 0
    # d1 = 1 + 0.5*3 - 2 = 0.5    A1 = 0.5 + 0.25*0   = 0.5
    # d0 = 1 + 0.5*2 - 1 = 1      A0 = 1   + 0.25*0.5 = 1.125
    args = dict(rewards=[1, 1, 1], values=[1, 2, 3], gamma=0.5, lam=0.5)
    none = [False] * 3
    assert gae(next_values=[2, 3, 4], terminated=none, done=none, **args).tolist() == [1.125, 0.5, 0]
    # Step 1 terminates: d1 = 1 - 2 = -1 with no bootstrap, and A2 does not flow back.
    # A0 = 1 + 0.25*(-1) = 0.75
    end = [False, True, False]
    assert gae(next_values=[2, 99, 4], terminated=end, done=end, **args).tolist() == [0.75, -1, 0]
    # Step 1 is truncated with a final-state value of 10: d1 = 1 + 0.5*10 - 2 = 4.
    # A0 = 1 + 0.25*4 = 2
    assert gae(next_values=[2, 10, 4], terminated=none, done=end, **args).tolist() == [2, 4, 0]


def test_a_rollout_runs_gae_over_each_env_stream():
    def row(env, value, reward, next_value, terminated=False):
        return Transition(env, torch.zeros(1), torch.ones(2, dtype=torch.bool), 0, 0.0,
                          value, reward, terminated, False, next_value)
    rollout = Rollout()
    # Env 0 is the first stream of the test above. Env 1: step 0 terminates, so
    # A = 2 - 0 = 2; then d = 0 + 0.5*5 - 1 = 1.5.
    for t in (row(0, 1, 1, 2), row(1, 0, 2, 1, terminated=True), row(0, 2, 1, 3),
              row(0, 3, 1, 4), row(1, 1, 0, 5)):
        rollout.add(t)
    data = rollout.tensors(gamma=0.5, lam=0.5)
    assert data["advantage"].tolist() == [1.125, 2, 0.5, 0, 1.5]
    assert data["return"].tolist() == [2.125, 2, 2.5, 3, 2.5]


def batch(env_ids, obs, rewards=None, terminated=None, truncated=None, final_obs=None):
    n = len(env_ids)
    info = {"action_mask": np.array([True, True, False])}
    final_obs = final_obs or [None] * n
    final_infos = [None if f is None else {"state": "/s/a.state", "outcome": "WON"} for f in final_obs]
    return Batch(np.array(env_ids), np.array(obs, dtype=np.float32), [info] * n,
                 np.array(rewards or [0.0] * n, dtype=np.float32), np.array(terminated or [False] * n),
                 np.array(truncated or [False] * n), final_obs, final_infos)


def test_truncation_bootstraps_from_the_final_observation_and_termination_does_not():
    torch.manual_seed(2)
    agent, norm = Agent(2, 3), ObsNorm(2)
    collector, rollout, episodes = Collector(agent, norm), Rollout(), []
    value = lambda obs: agent.value(norm(torch.tensor([obs], dtype=torch.float64))).item()

    collector.act(batch([0, 1], [[1, 2], [3, 4]]), rollout, episodes)
    assert len(rollout) == 0
    final = np.array([9, 9], dtype=np.float32)
    collector.act(batch([1], [[5, 6]], rewards=[1.0], truncated=[True], final_obs=[final]), rollout, episodes)
    v_final = value([9, 9])
    collector.act(batch([0], [[7, 8]], rewards=[2.0], terminated=[True], final_obs=[final]), rollout, episodes)

    truncated, terminated = rollout.rows
    assert (truncated.env_id, truncated.truncated, truncated.terminated) == (1, True, False)
    assert (terminated.env_id, terminated.truncated, terminated.terminated) == (0, False, True)
    assert truncated.next_value == pytest.approx(v_final) and v_final != 0
    adv = rollout.tensors(gamma=0.9, lam=0.95)["advantage"].tolist()
    assert adv[0] == pytest.approx(1.0 + 0.9 * v_final - truncated.value, abs=1e-5)
    assert adv[1] == pytest.approx(2.0 - terminated.value, abs=1e-5)
    assert episodes == [{"state": "a.state", "outcome": "WON", "return": 1.0, "length": 1, "faints": 0, "tally": {}, "result_mask": None, "route_step": None, "error": None},
                        {"state": "a.state", "outcome": "WON", "return": 2.0, "length": 1, "faints": 0, "tally": {}, "result_mask": None, "route_step": None, "error": None}]


def test_an_env_with_no_valid_action_is_an_error():
    stuck = batch([0], [[1, 2]])
    stuck.infos = [{"action_mask": np.zeros(3, dtype=bool), "state": "/s/a.state"}]
    with pytest.raises(RuntimeError, match="env 0 has no valid action"):
        Collector(Agent(2, 3), ObsNorm(2)).act(stuck, Rollout(), [])


def test_training_learns_the_bandit(tmp_path):
    cfg = Config(rollout=256, lr=3e-3, checkpoint_every=100)
    train(BANDITS, str(tmp_path), 256 * 20, seed=0, cfg=cfg, log=lambda *_: None)
    log = rows(tmp_path)
    assert log[0]["mean_return"] < 0 and log[0]["win_rate"] < 0.2
    assert log[-1]["mean_return"] > 3 and log[-1]["win_rate"] > 0.5
    assert log[-1]["states"]["bandit.state"]["mean_length"] == 5
    assert log[-1]["entropy"] < log[0]["entropy"]


def test_resume_continues_from_the_saved_step_count(tmp_path):
    run, messages = str(tmp_path), []
    cfg = Config(rollout=64, checkpoint_every=2)
    first = train(BANDITS, run, 64 * 3, seed=0, cfg=cfg, log=messages.append)
    before = rows(run)
    assert [r["update"] for r in before] == [1, 2, 3] and before[-1]["decisions"] == first

    # A kill after update 3 was logged but before its checkpoint: update 2's is the newest.
    os.remove(latest_checkpoint(run))
    saved = torch.load(latest_checkpoint(run), weights_only=True)
    assert (saved["update"], saved["decisions"]) == (2, before[1]["decisions"])

    # A learning rate of 0 keeps the weights, so the next checkpoint shows what was loaded.
    second = train(BANDITS, run, saved["decisions"] + 64, seed=0,
                   cfg=Config(rollout=64, checkpoint_every=2, lr=0.0), log=messages.append)
    after = rows(run)
    assert f"update 2, {saved['decisions']} decisions" in " ".join(messages)
    assert after[:2] == before[:2]
    assert [r["update"] for r in after] == [1, 2, 3]
    assert 64 <= after[2]["decisions"] - saved["decisions"] < 64 + len(BANDITS)
    assert second == after[-1]["decisions"]
    resumed = torch.load(latest_checkpoint(run), weights_only=True)
    assert resumed["update"] == 3
    for key, tensor in saved["agent"].items():
        assert torch.equal(resumed["agent"][key], tensor)

    assert train(BANDITS, run, second, seed=0, cfg=cfg, log=messages.append) == second
    assert rows(run) == after


def test_a_tripped_thermal_guard_stops_the_run_at_a_checkpoint(tmp_path):
    guard = types.SimpleNamespace(temp=55.0, tripped=threading.Event())

    def log(message):
        if message.startswith("update 2 "):
            guard.tripped.set()
    cfg = Config(rollout=64, checkpoint_every=100)
    decisions = train(BANDITS, str(tmp_path), 64 * 50, cfg=cfg, guard=guard, log=log)
    log_rows = rows(tmp_path)
    assert [r["update"] for r in log_rows] == [1, 2] and log_rows[-1]["cpu_temp"] == 55.0
    saved = torch.load(latest_checkpoint(str(tmp_path)), weights_only=True)
    assert (saved["update"], saved["decisions"]) == (2, decisions) and decisions == log_rows[-1]["decisions"]


def test_resume_refuses_a_checkpoint_from_another_observation_layout(tmp_path):
    cfg = Config(rollout=32, checkpoint_every=1)
    train(BANDITS, str(tmp_path), 32, cfg=cfg, log=lambda *_: None)
    path = latest_checkpoint(str(tmp_path))
    state = torch.load(path, weights_only=True)
    state["obs_dim"] = 111
    torch.save(state, path)
    with pytest.raises(RuntimeError, match="Start a new --run-dir"):
        train(BANDITS, str(tmp_path), 64, cfg=cfg, log=lambda *_: None)


class WideBanditEnv(BanditEnv):
    """The bandit with two values appended to its observation, which the reward ignores."""
    observation_space = gym.spaces.Box(0, 1, (5,), np.float32)

    def _obs(self):
        return np.concatenate([super()._obs(), self.np_random.random(2, dtype=np.float32)])


def test_a_widened_checkpoint_plays_as_before_and_trains_on(tmp_path):
    old_run, new_run = str(tmp_path / "old"), str(tmp_path / "new")
    train(BANDITS, old_run, 64 * 2, seed=0, cfg=Config(rollout=64, checkpoint_every=1), log=lambda *_: None)
    old = torch.load(latest_checkpoint(old_run), weights_only=True)
    os.makedirs(new_run)
    save_checkpoint(new_run, widen_checkpoint(old, 5))

    before, before_norm = load_policy(latest_checkpoint(old_run))
    after, after_norm = load_policy(latest_checkpoint(new_run))
    x = torch.rand(16, 5, dtype=torch.float64)
    mask = torch.ones(16, 4, dtype=torch.bool)
    assert torch.equal(after_norm(x)[:, :3], before_norm(x[:, :3]))
    assert torch.allclose(after.log_probs(after_norm(x), mask), before.log_probs(before_norm(x[:, :3]), mask))
    assert torch.allclose(after.value(after_norm(x)), before.value(before_norm(x[:, :3])))

    # The optimizer's state fits the wider net: training resumes from it.
    train([WideBanditEnv] * 4, new_run, old["decisions"] + 64, seed=0, cfg=Config(rollout=64, checkpoint_every=1),
          log=lambda *_: None)
    assert torch.load(latest_checkpoint(new_run), weights_only=True)["update"] == old["update"] + 1


class RunBanditEnv(BanditEnv):
    """The bandit with a fifth action, always masked: the policy should play as before."""
    action_space = gym.spaces.Discrete(5)
    MASK = np.array([True, True, True, False, False])


def test_a_checkpoint_widened_with_a_new_action_plays_as_before(tmp_path):
    old_run, new_run = str(tmp_path / "old"), str(tmp_path / "new")
    train(BANDITS, old_run, 64 * 2, seed=0, cfg=Config(rollout=64, checkpoint_every=1), log=lambda *_: None)
    old = torch.load(latest_checkpoint(old_run), weights_only=True)
    new = widen_checkpoint(old, 3, 5)
    assert new["n_actions"] == 5 and new["agent"]["actor.4.weight"].shape[0] == 5
    os.makedirs(new_run)
    save_checkpoint(new_run, new)
    before, norm = load_policy(latest_checkpoint(old_run))
    after, _ = load_policy(latest_checkpoint(new_run))
    x = norm(torch.rand(16, 3, dtype=torch.float64))
    with torch.no_grad():
        assert torch.equal(after.actor(x)[:, :4], before.actor(x))
        assert after.actor(x)[:, 4].abs().max() < 0.1                     # as a new action at the start
    mask = torch.ones(16, 5, dtype=torch.bool)
    mask[:, 4] = False
    assert torch.allclose(after.log_probs(x, mask)[:, :4], before.log_probs(x, mask[:, :4]))

    train([RunBanditEnv] * 4, new_run, old["decisions"] + 64, seed=0, cfg=Config(rollout=64, checkpoint_every=1),
          log=lambda *_: None)                                            # the optimizer's state fits
    assert torch.load(latest_checkpoint(new_run), weights_only=True)["update"] == old["update"] + 1


def test_a_reset_action_starts_over_and_the_others_stay(tmp_path):
    run = str(tmp_path / "run")
    train(BANDITS, run, 64 * 2, seed=0, cfg=Config(rollout=64, checkpoint_every=1), log=lambda *_: None)
    old = torch.load(latest_checkpoint(run), weights_only=True)
    new = reset_action(old, 2)
    before, after = Agent(3, 4), Agent(3, 4)
    before.load_state_dict(old["agent"])
    after.load_state_dict(new["agent"])
    x = torch.rand(16, 3)
    with torch.no_grad():
        a, b = before.actor(x), after.actor(x)
    assert torch.equal(a[:, [0, 1, 3]], b[:, [0, 1, 3]])
    row, bias = new["agent"]["actor.4.weight"][2], new["agent"]["actor.4.bias"][2]
    assert row.norm().item() == pytest.approx(0.01) and bias == 0 and b[:, 2].abs().max() < 0.1   # as at the start
    assert not torch.equal(row, old["agent"]["actor.4.weight"][2])
    i = list(new["agent"]).index("actor.4.weight")
    assert not new["optimizer"]["state"][i]["exp_avg"][2].any() and old["optimizer"]["state"][i]["exp_avg"][2].any()

    os.remove(latest_checkpoint(run))       # training resumes from it
    save_checkpoint(run, new)
    train(BANDITS, run, new["decisions"] + 64, seed=0, cfg=Config(rollout=64, checkpoint_every=1), log=lambda *_: None)
    assert torch.load(latest_checkpoint(run), weights_only=True)["update"] == new["update"] + 1


def test_evaluation_plays_the_requested_episodes_in_every_env():
    torch.manual_seed(0)
    episodes = evaluate(Agent(3, 4), ObsNorm(3), BANDITS, episodes_per_env=3, seed=1)
    assert collections.Counter(e["env"] for e in episodes) == {0: 3, 1: 3, 2: 3, 3: 3}
    assert {e["length"] for e in episodes} == {5} and {e["outcome"] for e in episodes} <= {"WON", "LOST"}


def test_greedy_evaluation_never_takes_a_masked_action():
    agent = Agent(3, 4)
    with torch.no_grad():
        agent.actor[-1].bias[3] = 30.0      # BanditEnv raises if the masked action 3 is taken
    assert len(evaluate(agent, ObsNorm(3), BANDITS, episodes_per_env=2, greedy=True)) == 8


def test_a_trained_checkpoint_evaluates_as_well_as_it_trained(tmp_path):
    cfg = Config(rollout=256, lr=3e-3, checkpoint_every=100)
    train(BANDITS, str(tmp_path), 256 * 20, seed=0, cfg=cfg, log=lambda *_: None)
    agent, norm = load_policy(latest_checkpoint(str(tmp_path)))
    sampled = episode_stats(evaluate(agent, norm, BANDITS, episodes_per_env=10, seed=2))
    greedy = episode_stats(evaluate(agent, norm, BANDITS, episodes_per_env=10, greedy=True, seed=2))
    assert sampled["win_rate"] > 0.5 and greedy["win_rate"] >= sampled["win_rate"]
    assert set(greedy["states"]) == {"bandit.state"}


class FaintEnv(gym.Env):
    """Every episode is 3 steps and is won. Action 0 reports a player faint, action 1 doesn't."""
    observation_space = gym.spaces.Box(0, 1, (2,), np.float32)
    action_space = gym.spaces.Discrete(2)
    MASK = np.array([True, True])

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.t = 0
        return np.zeros(2, np.float32), {"action_mask": self.MASK}

    def step(self, action):
        self.t += 1
        info = {"action_mask": self.MASK, "state": "/states/faint.state",
                "events": ["PLAYER_FAINTED"] if action == 0 else []}
        # Action 0 is an attack that spends its last PP, and the ace faints; action 1 a switch.
        info.update({"pick": "super", "move": "Ember", "pp_before": 1, "fainted_strengths": [1.0]} if action == 0
                    else {"pick": "switch", "move": None, "pp_before": None, "fainted_strengths": []})
        if self.t == 3:
            info.update(outcome="WON", result_mask=1)
        return np.zeros(2, np.float32), 0.0, self.t == 3, False, info


def test_evaluation_counts_faints_and_clean_wins():
    for action, faints, clean in ((0, 3, 0.0), (1, 0, 1.0)):
        agent = Agent(2, 2)
        with torch.no_grad():
            agent.actor[-1].bias[action] = 30.0
        stats = episode_stats(evaluate(agent, ObsNorm(2), [FaintEnv] * 2, episodes_per_env=2, greedy=True))
        assert (stats["win_rate"], stats["mean_faints"], stats["clean_win_rate"]) == (1.0, faints, clean)
        assert stats["mean_ace_faints"] == faints and stats["mean_other_faints"] == 0
        assert stats["picks"] == ({"super": 12} if action == 0 else {"switch": 12})
        assert stats["moves"] == ({"Ember": 12} if action == 0 else {})
        assert stats["pp_ran_dry"] == (12 if action == 0 else 0) and stats["result_mismatches"] == 0


def test_episode_stats_split_faints_by_strength_and_flag_results_the_game_contradicts():
    eps = [{"state": "s", "outcome": "WON", "return": 0.0, "length": 2, "faints": 2, "result_mask": 1,
            "tally": {"ace_faints": 1, "other_faints": 1, "pick.status": 1, "move.Growl": 1}},
           {"state": "s", "outcome": "WON", "return": 0.0, "length": 1, "faints": 0, "result_mask": 2, "tally": {}},
           {"state": "s", "outcome": "STUCK", "return": 0.0, "length": 1, "faints": 0, "result_mask": 0, "tally": {}}]
    stats = episode_stats(eps)["states"]["s"]
    assert (stats["mean_ace_faints"], stats["mean_other_faints"]) == (1 / 3, 1 / 3)
    assert stats["picks"] == {"status": 1} and stats["moves"] == {"Growl": 1}
    assert _tally({"pick": "ball", "battle_outcome": "CAUGHT", "catch_chance": True}) == {"pick.ball": 1, "catch_battle.CAUGHT": 1}
    assert _tally({"battle_outcome": "WON", "catch_chance": False}) == {}
    assert stats["catch_battles"] == {} and "boss_fights" not in stats
    party = [["Shinx", 16, "caught"], ["Turtwig", 16, "starter"]]
    ends = [dict(eps[0], tally={"catch_battle.CAUGHT": 2}, caught_alive=1, caught_level=9, boss_fights=1,
                 boss_parties=[party], team=2.0, caught=2, end_battle="Roark", balls_left=24, route_step=80,
                 deaths=[[54, "Zubat", 13, "wild", "Geodude", 11], [81, "Shinx", 16, "Roark", "Cranidos", 16]]),
            dict(eps[1], caught_alive=0, caught_level=0, boss_fights=0, boss_parties=[], team=1.0,
                 caught=0, end_battle="wild, Route 202", balls_left=30, route_step=12,
                 deaths=[[54, "Zubat", 12, "wild", "Geodude", 10]])]
    run = episode_stats(ends)
    assert run["catch_battles"] == {"CAUGHT": 2}
    assert (run["mean_caught_alive"], run["max_caught_level"], run["boss_fights"]) == (0.5, 9, 1)
    assert run["boss_parties"] == [party] and "boss_parties" not in stats
    assert run["mean_team"] == 1.5 and "mean_team" not in stats
    assert (run["mean_caught"], run["mean_balls_left"]) == (1.0, 27.0) and "mean_caught" not in stats
    assert run["end_steps"] == {12: 1, 80: 1} and run["end_battles"] == {"Roark": 1, "wild, Route 202": 1}
    assert run["deaths"] == {"54: Zubat vs Geodude": 2, "81: Shinx vs Cranidos": 1}
    assert stats["result_mismatches"] == 1, "a WON the game recorded as a loss; STUCK has no result to check"


def test_training_logs_count_faints_and_clean_wins(tmp_path):
    train([FaintEnv] * 2, str(tmp_path), 64, seed=0, cfg=Config(rollout=64), log=lambda *_: None)
    row = rows(tmp_path)[-1]
    assert row["win_rate"] == 1.0 and 0 < row["mean_faints"] < 3
    assert row["clean_win_rate"] < 1.0 and row["states"]["faint.state"]["clean_win_rate"] == row["clean_win_rate"]
    assert row["mean_ace_faints"] == row["mean_faints"] and set(row["picks"]) <= {"super", "switch"}


def test_episode_stats_count_why_runs_ended_on_a_route_error():
    run = {"state": "", "return": 0.0, "length": 3, "faints": 0, "tally": {}, "result_mask": None, "route_step": 12}
    eps = [{**run, "outcome": "route_error", "error": "stuck walking to (1, 2)"},
           {**run, "outcome": "route_error", "error": "stuck walking to (1, 2)"},
           {**run, "outcome": "wipe", "error": None}]
    assert episode_stats(eps)["errors"] == {"stuck walking to (1, 2)": 2}
    assert "errors" not in episode_stats(eps[2:])
