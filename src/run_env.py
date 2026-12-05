"""A whole run as one episode: from the starter choice to Roark's badge, a wipe, or a budget of
decisions, under the Nuzlocke rules (NEXT_PHASE step 3).

The agent makes every decision the run brings: the starter first, then each battle's moves and
switches, the ball where the rules allow a catch, and at each Pokémon Center which living
Pokémon to take along and which to leave in the PC, within the rules (pc_options), and which
of them leads. The walk
between them is scripted (route.py). Observations and actions are the battle env's, so one
policy plays both.
"""
from __future__ import annotations
import glob
import json
import os
import uuid

import gymnasium as gym
import numpy as np
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pynds

import battle_env as BE
import gen4
import nuzlocke
import romdata
import route
import scenario

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START_STATE = os.path.join(ROOT, "states/milestones/01_starter_choice.state")
STARTERS = (387, 390, 393)          # the briefcase's balls, left to right: Turtwig, Chimchar, Piplup
BOSSES = {route.ROARK: "Roark"}     # trainer id -> the capped boss it is (nuzlocke.Rules.level_caps)
BOSS_REWARD = 20.0
# Paid as a capped boss's battle starts: DOOR_REWARD times level / cap for each party Pokémon,
# all at or under the cap since the boss took the party (PROGRESS §76, the user's call). Unlike
# the team score it isn't paid back, so a team trained up for the boss counts even if he wins.
DOOR_REWARD = 100.0
# A run whose route ends without the badge is paid as a loss: Roark turned the party down, so it
# never got to fight him. Without it, a lone starter far over his cap ends its run at no cost.
NO_BADGE_REWARD = BE.REWARDS[BE.Event.LOST]
# A catch ends a wild battle without the knockout and win that would pay 6, and its worth shows
# only battles later. A lone starter also risks a wipe while it throws: at 10, trying to catch
# still lost about 2 a battle (PROGRESS §50). At 20 it gained, but the agent threw so rarely that
# it never learned so (§52). At 50 a catch clearly pays; the rules still allow one per route.
# Since §65 it is paid through the team score, so a catch's death takes it back.
CATCH_REWARD = 50.0
# The team score (NEXT_PHASE 3.11 j; Ng, Harada and Russell 1999): each decision also pays
# gamma * phi(next) - phi(now). phi sums, over the living Pokémon at or under the cap,
# TEAM_SCORE times level / cap, and CATCH_REWARD for each caught on the run; it is 0 once the run
# is over. A catch pays at once, and its death or a step over the cap takes back all it earned.
# Shaping of this form leaves the best policy as it was: it pays sooner what the run pays anyway,
# and can't be farmed.
TEAM_SCORE = 50.0
MAX_DECISIONS = 3000
RESTARTS_PER_STEP = 20      # restart states kept for each route step; the oldest go first
CATCH_TAG = "_catch"        # ends the name of a restart state whose battle allows a catch


PC_TAKE, PC_LEAVE = 0, 1     # a PC choice's actions: take this Pokémon along, or leave it in the PC


def pc_options(levels: list[int], k: int, taken: list[bool], cap: int | None) -> tuple[bool, bool]:
    """Whether the k-th living Pokémon of a PC choice (the party's first, then the PC's) may be
    taken along, and whether it may be left in the PC, given the choices before it. The rules:
    a party of 1 to 6, and, with cap, no Pokémon over it while any is at or under it (else the
    cap can't be met, and the boss turns the party down). A fainted Pokémon is no choice: it
    stays in the PC."""
    capped = cap is not None and any(level <= cap for level in levels)
    allowed = [not (capped and level > cap) for level in levels]
    return allowed[k] and sum(taken) < scenario.PARTY_SLOTS, sum(taken) > 0 or any(allowed[k + 1:])


def living(nds, run: nuzlocke.Run) -> list[tuple[int, bool]]:
    """(level, caught on the run) of each of a run's living Pokémon, in the party and the PC."""
    party = [m for m in gen4.read_party(nds) if m.hp > 0]
    box = [gen4.decode_mon(scenario.encode_mon(m)) for m in scenario.read_box_data(nds).values()]
    return [(m.level, nuzlocke.line_of(m.species) in run.caught_lines) for m in party + box if m.pid not in run.dead]


def past_cap(team: list[tuple[int, bool]], cap: int | None) -> bool:
    """No living Pokémon is at or under the cap: the boss turns down every party the run can
    make (pc_options), so the run can't win."""
    return cap is not None and bool(team) and min(level for level, _ in team) > cap


def team_score(team: list[tuple[int, bool]], cap: int | None) -> float:
    """phi of the team score (TEAM_SCORE)."""
    return sum(TEAM_SCORE * level / cap + CATCH_REWARD * caught for level, caught in team if level <= cap) if cap else 0.0


def door_reward(levels: list[int], cap: int | None) -> float:
    """DOOR_REWARD's pay for a party of these levels at a boss with this cap."""
    return sum(DOOR_REWARD * level / cap for level in levels if level <= cap) if cap else 0.0


def starter_snapshot() -> BE.Snapshot:
    """The three starters as a party, each as a run would get it (level 5, its level-up moves),
    with no enemy: the observation of the starter choice. Action k picks starter k."""
    mons = []
    for species in STARTERS:
        stats = romdata.calc_stats(species, 5, [15] * 6, [0] * 6, 0)
        moves = list(romdata.default_moves(species, 5))
        mons.append(gen4.Mon(pid=0, checksum_ok=True, species=species, moves=moves,
                             pp=[romdata.move(m).pp for m in moves], level=5, hp=stats[0], max_hp=stats[0]))
    return BE.Snapshot(tuple(mons), (), None, None, (6,) * 8, (6,) * 8)


class RunEnv(gym.Env):
    """One step is one decision. Episode end: terminated on Roark's badge ("badge"), a lost
    battle ("wipe"), the route ending without the badge ("no_badge": Roark turned down a party
    over his level cap), or no living Pokémon left at or under the cap ("over_cap": he would
    turn down every party); truncated on the decision budget ("budget"), a battle the env
    couldn't play ("stuck") or a script that couldn't go on ("route_error").

    Rewards: the battle env's in every battle, plus BOSS_REWARD for each capped boss beaten,
    DOOR_REWARD as each capped boss's battle starts, with the decision that led to it (none for
    one reached in reset, such as a restart's), NO_BADGE_REWARD when the run ends without the
    badge at "no_badge" or "over_cap", and the team score (TEAM_SCORE), whose discount is gamma,
    the learner's. A catch is paid through the team score.

    Restart states, for training only (NEXT_PHASE step 3.10): with restart_dir set, every battle
    a run reaches leaves a state saved as it starts, with the run's bookkeeping beside it. A reset
    then starts from one of them with probability restart_share: it picks a route step at random
    among those with restarts, so later battles get practice while most runs still die early,
    then a state of that step. With catch_restart_share, that share of restarts instead picks
    among the states whose battle allows a catch, which are otherwise rare (PROGRESS §54). A
    run that counts plays from the starter choice. A restart state with no living Pokémon at
    or under the cap is dropped when picked, since its run is already over.

    Each observation also shows the run's state: whether this battle allows a catch, how far
    along the route the run is, and the next boss's level cap."""
    metadata = {"render_modes": []}

    def __init__(self, start_state: str = START_STATE, rom: str = BE.DEFAULT_ROM, rules: nuzlocke.Rules | None = None,
                 max_decisions: int = MAX_DECISIONS, log_path: str | None = None, route_actions=route.ROUTE,
                 restart_dir: str | None = None, restart_share: float = 0.0, catch_restart_share: float = 0.0,
                 gamma: float = 0.999):
        self.start_state, self.rules, self.max_decisions = start_state, rules or nuzlocke.Rules(), max_decisions
        self.route_actions, self.restart_dir, self.restart_share = route_actions, restart_dir, restart_share
        self.catch_restart_share, self.gamma = catch_restart_share, gamma
        if restart_dir:
            os.makedirs(restart_dir, exist_ok=True)
        self.battle = BE.BattleEnv([], rom=rom, log_path=log_path)
        self.nds = self.battle.nds
        self.action_space = gym.spaces.Discrete(BE.N_ACTIONS)
        self.observation_space = gym.spaces.Box(-1.0, 1.0, (BE.OBS_SIZE,), np.float32)

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.battle.np_random = self.np_random              # battle seeds follow the run's seed
        self.run = nuzlocke.Run(self.rules)
        self.runner = route.Runner(self.nds, self.route_actions)
        self.decisions, self.ret, self.battles, self.end = 0, 0.0, [], None
        self.kind, self.restart, self.starter = None, None, None
        self.phi = 0.0                                  # the team score's phi, as of the last event (_advance)
        self.door = 0.0                                 # DOOR_REWARD earned since the last decision, not yet paid
        self.team = []                                  # living Pokémon at or under the cap at each event, for the logs
        self.last_battle = None                         # the trainer, or "wild" and the area, of the last battle, for the logs
        self.start = "fresh"                            # how the run started, for the logs (see _load_restart)
        resume = self._load_restart() if self.restart_share and self.np_random.random() < self.restart_share else None
        if resume is None:
            self.nds.load_state_from_file(self.start_state)
            self.nds.tick(2)
        self.script = self.runner.play(resume)
        obs, info = self._advance(None)
        self.door = 0.0                                 # no decision led to a boss battle reached here
        info["restart"] = self.restart
        self._show_run(obs, info)
        return obs, info

    def _show_run(self, obs, info):
        if info.get("decision") is None:                    # the run is over
            return
        obs[BE.OBS_SLICES["catch_allowed"]] = info["decision"] == "battle" and self.battle.catch_allowed
        obs[BE.OBS_SLICES["route_progress"]] = self.runner.at / len(self.runner.route)
        obs[BE.OBS_SLICES["run_level_cap"]] = (self.run.level_cap() or 0) / 100

    def _restart_files(self) -> dict[int, list[str]]:
        by_step = {}
        for path in glob.glob(os.path.join(self.restart_dir or "", "*.json")):
            by_step.setdefault(int(os.path.basename(path).split("_")[0]), []).append(path)
        return by_step

    def _load_restart(self):
        """Load a restart state and its bookkeeping. Returns the runner's resume point, or None
        when there is none yet or the one picked was trimmed away by another worker meanwhile."""
        by_step = self._restart_files()
        if not by_step:
            return None
        catchable = sorted(p for paths in by_step.values() for p in paths if p.endswith(CATCH_TAG + ".json"))
        start = "restart"
        if self.catch_restart_share and catchable and self.np_random.random() < self.catch_restart_share:
            meta_path = catchable[int(self.np_random.integers(len(catchable)))]
            start = "catch_restart"
        else:
            steps = sorted(by_step)
            meta_path = by_step[steps[int(self.np_random.integers(len(steps)))]]
            meta_path = meta_path[int(self.np_random.integers(len(meta_path)))]
        try:
            with open(meta_path) as f:
                meta = json.load(f)
            if not (meta["at"] < len(self.runner.route) and meta.get("action") == repr(self.runner.route[meta["at"]])):
                self._drop_restart(meta_path)                   # saved on an older route: its step moved
                return None
            self.nds.load_state_from_file(meta_path.removesuffix(".json") + ".state")
        except (OSError, ValueError, FileNotFoundError):
            return None
        self.nds.tick(2)
        r = meta["run"]
        run = nuzlocke.Run(self.rules, routes=dict(r["routes"]), caught_lines=set(r["caught_lines"]),
                           dead=set(r["dead"]), beaten=set(r["beaten"]))
        if past_cap(living(self.nds, run), run.level_cap()):
            self._drop_restart(meta_path)
            return None
        self.run = run
        self.runner.trainers_beaten, self.starter = list(meta["trainers_beaten"]), meta["starter"]
        self.restart, self.restart_at, self.start = os.path.basename(meta_path).removesuffix(".json"), meta["at"], start
        return meta["at"], meta["sub"]

    def _restart_meta(self) -> dict:
        """The run's bookkeeping as the battle starts, before its encounter uses up the route."""
        return {"at": self.runner.at, "sub": self.runner.sub, "action": repr(self.runner.route[self.runner.at]),
                "starter": self.starter,
                "trainers_beaten": list(self.runner.trainers_beaten),
                "run": {"routes": dict(self.run.routes), "caught_lines": sorted(self.run.caught_lines),
                        "dead": sorted(self.run.dead), "beaten": sorted(self.run.beaten)}}

    def _save_restart(self, meta: dict, catch: bool):
        """Save the battle that just started, with the bookkeeping from before it, as a restart
        state. catch: the battle allows a catch and the bag has a ball."""
        name = f"{self.runner.at:03d}_{uuid.uuid4().hex[:12]}" + (CATCH_TAG if catch else "")
        base = os.path.join(self.restart_dir, name)
        self.nds.save_state_to_file(base + ".state.tmp")
        with open(base + ".json.tmp", "w") as f:
            json.dump(meta, f)
        os.replace(base + ".state.tmp", base + ".state")
        os.replace(base + ".json.tmp", base + ".json")                 # last: a reader finds both files
        def age(path):
            try:
                return os.path.getmtime(path)
            except FileNotFoundError:                                   # another worker trimmed it
                return 0.0
        same_step = sorted(self._restart_files().get(self.runner.at, []), key=age)
        for old in same_step[:-RESTARTS_PER_STEP]:
            self._drop_restart(old)

    @staticmethod
    def _drop_restart(meta_path: str):
        for path in (meta_path, meta_path.removesuffix(".json") + ".state"):
            try:
                os.remove(path)
            except FileNotFoundError:                                   # another worker dropped it
                pass

    def _advance(self, value):
        """Play the route to the next decision. Returns (obs, info); sets self.end when the run is over."""
        while True:
            try:
                event = self.script.send(value) if self.kind or value is not None else next(self.script)
            except StopIteration:
                return self._finish("badge" if gen4.read_badges(self.nds) & 1 else "no_badge")
            except route.RunOver as e:
                return self._finish(e.args[0])
            except route.RouteError as e:
                return self._finish("route_error", error=str(e))
            team = living(self.nds, self.run)
            if past_cap(team, self.run.level_cap()):
                return self._finish("over_cap")
            self.phi = team_score(team, self.run.level_cap())
            self.team.append(sum(level <= (self.run.level_cap() or level) for level, _ in team))
            if event == ("starter",):
                self.kind = "starter"
                mask = np.zeros(BE.N_ACTIONS, dtype=bool)
                mask[:len(STARTERS)] = True
                return BE.observation(starter_snapshot(), 0, 1), {"action_mask": mask, "decision": "starter"}
            if event[0] in ("candy", "hold"):
                self.kind = event[0]
                return self._bag_choice(event[1] if event[0] == "hold" else None)
            if event[0] == "pc":
                self.kind = "pc"
                self._pc_start(event[1])
                if (asked := self._pc_next()) is not None:
                    return asked
                value = self._pc_answer()
                continue
            # Not again for the battle a restart resumes, and not inside a heal trip: a restart
            # replays its route action from the start, and a trip half done can't be.
            save = self.restart_dir and not (self.restart and self.kind is None) and not self.runner.in_trip
            meta = self._restart_meta() if save else None
            self.kind = "battle"
            self.trainer = self.nds.memory.read_u16(False, gen4.resolve(self.nds)["enemyTrainerID"])
            catch = self._encounter() if not self.trainer else False
            if self.trainer in BOSSES:
                self.door += door_reward([m.level for m in gen4.read_party(self.nds) if m.hp > 0], self.run.level_cap())
            if save:        # the encounter only reads the game, so the state is still the battle's start
                a = gen4.resolve(self.nds)
                self._save_restart(meta, catch and bool(gen4.read_bag(self.nds, a)["balls"]))
            try:
                obs, info = self.battle.reset(options={"attach": True, "catch": catch})
            except RuntimeError:                            # over before any decision
                value = "ENDED"
                continue
            info["decision"] = "battle"
            self.chance = bool(info["action_mask"][BE.BALL_ACTION])     # a ball can be thrown in this battle
            return obs, info

    def _bag_choice(self, item):
        """After the nurse: a Rare Candy (item None) or `item` to hold, for which party Pokémon,
        or BE.BAG_DONE for none. A fainted Pokémon is no choice, nor a candy for one at the
        level cap, or at level 100 once there is none."""
        party = gen4.read_party(self.nds)
        mask = np.zeros(BE.N_ACTIONS, dtype=bool)
        limit = self.run.level_cap() or 100                 # no candy past the cap (NEXT_PHASE 3.11 k)
        mask[:len(party)] = [m.hp > 0 and (item is not None or m.level < limit) for m in party]
        mask[BE.BAG_DONE] = True
        obs = BE.bag_observation(party, self.run.level_cap(), route.bag_count(self.nds, BE.RARE_CANDY), item)
        return obs, {"action_mask": mask, "decision": self.kind}

    def _pc_start(self, cap):
        """A Pokémon Center's PC choice. A fainted Pokémon counts as dead (Nuzlocke) and is no
        choice; the living ones are asked in turn, the party's first, then up to BE.PC_OFFER in
        the PC, in box order."""
        party = gen4.read_party(self.nds)
        for m in party:
            if m.hp == 0:
                self.run.fainted(m.pid)
        box = [(slot, gen4.decode_mon(scenario.encode_mon(m))) for slot, m in scenario.read_box_data(self.nds).items()
               if m.pid not in self.run.dead][:BE.PC_OFFER]
        living = [k for k, m in enumerate(party) if m.pid not in self.run.dead]
        self.pc = {"party": party, "box": box, "cap": cap,
                   "positions": living + [6 + i for i in range(len(box))],
                   "levels": [party[k].level for k in living] + [m.level for _, m in box], "taken": []}

    def _pc_next(self):
        """The next PC choice that is the agent's, as (obs, info); the rules settle the rest.
        None once all are made."""
        pc = self.pc
        while (k := len(pc["taken"])) < len(pc["positions"]):
            can_take, can_leave = pc_options(pc["levels"], k, pc["taken"], pc["cap"])
            if not (can_take and can_leave):
                pc["taken"].append(can_take)
                continue
            taken = np.zeros(6 + BE.PC_OFFER, dtype=np.float32)
            taken[[p for p, t in zip(pc["positions"], pc["taken"]) if t]] = 1.0
            mask = np.zeros(BE.N_ACTIONS, dtype=bool)
            mask[[PC_TAKE, PC_LEAVE]] = True
            obs = BE.pc_observation(pc["party"], [m for _, m in pc["box"]], pc["positions"][k], taken,
                                    self.run.level_cap())
            return obs, {"action_mask": mask, "decision": "pc"}
        team = self._pc_team()
        if "lead" not in pc and len(team) > 1:          # then which of the new party leads
            mask = np.zeros(BE.N_ACTIONS, dtype=bool)
            mask[:len(team)] = True
            return BE.lead_observation(team, self.run.level_cap()), {"action_mask": mask, "decision": "lead"}
        return None

    def _pc_team(self):
        """The party the PC choices make, in its order: the party's Pokémon taken along, then the PC's."""
        pc = self.pc
        taken = {p for p, t in zip(pc["positions"], pc["taken"]) if t}
        return ([m for k, m in enumerate(pc["party"]) if k in taken]
                + [m for i, (_, m) in enumerate(pc["box"]) if 6 + i in taken])

    def _pc_answer(self):
        """The runner's answer: the party slots to leave in the PC, the box slots to take, and which
        Pokémon of the new party leads."""
        pc = self.pc
        taken = {p for p, t in zip(pc["positions"], pc["taken"]) if t}
        leave = [k for k in range(len(pc["party"])) if k not in taken]
        return leave, [slot for i, (slot, _) in enumerate(pc["box"]) if 6 + i in taken], pc.get("lead", 0)

    def _encounter(self) -> bool:
        """The rules' answer for a wild battle that just started: may the agent throw a ball?"""
        a = gen4.resolve(self.nds)
        foe = gen4.read_party(self.nds, a["enemyBase"])[0]
        trainer_id = scenario.read_party_data(self.nds)[0]["ot_id"]
        return self.run.encounter(gen4.read_location(self.nds).name, foe.species, scenario.is_shiny(foe.pid, trainer_id))

    def _finish(self, end: str, **extra):
        self.end = end
        return np.zeros(BE.OBS_SIZE, dtype=np.float32), {"action_mask": np.zeros(BE.N_ACTIONS, dtype=bool),
                                                          "decision": None, **extra}

    def step(self, action):
        if self.end:
            raise RuntimeError("step() after the run ended; call reset()")
        self.decisions += 1
        reward, phi = 0.0, self.phi
        if self.kind == "starter":
            self.starter = STARTERS[int(action)]
            obs, info = self._advance(int(action))
        elif self.kind in ("candy", "hold"):
            slot = None if int(action) == BE.BAG_DONE else int(action)
            pick = f"{self.kind}_{'none' if slot is None else 'used'}"
            if self.kind == "candy" and slot is not None:       # who gets it: the starter or a catch
                caught = nuzlocke.line_of(gen4.read_party(self.nds)[slot].species) in self.run.caught_lines
                pick = "candy_caught" if caught else "candy_starter"
            obs, info = self._advance(slot)
            info["pick"] = pick
        elif self.kind == "pc":
            if len(self.pc["taken"]) < len(self.pc["positions"]):
                self.pc["taken"].append(int(action) == PC_TAKE)
                pick = "pc_take" if int(action) == PC_TAKE else "pc_leave"
            else:                                       # the lead
                self.pc["lead"] = int(action)
                pick = "lead_kept" if int(action) == 0 else "lead_changed"
            asked = self._pc_next()
            obs, info = asked if asked is not None else self._advance(self._pc_answer())
            info["pick"] = pick
        else:
            obs, reward, term, trunc, info = self.battle.step(action)
            if term or trunc:
                outcome, last, chance = info["outcome"], info, self.chance
                died = [m for m in self.battle.snap.player if m.hp == 0 and m.pid not in self.run.dead]
                for m in died:
                    self.run.fainted(m.pid)
                if outcome == "CAUGHT":         # paid through the team score, from the next event on
                    self.run.caught(self.battle.snap.enemy[self.battle.snap.enemy_active or 0].species)
                if outcome == "WON" and self.trainer in BOSSES:
                    self.run.boss_beaten(BOSSES[self.trainer])
                    reward += BOSS_REWARD
                self.battles.append({"trainer": self.trainer, "outcome": outcome, "turns": self.battle.turn,
                                     **({"party": self._party_log()} if self.trainer in BOSSES else {}),
                                     **({"died": self._death_log(died)} if died else {})})
                self.last_battle = (romdata.trainer_name(self.trainer) if self.trainer
                                    else f"wild, {gen4.read_location(self.nds).name}")
                if outcome == "STUCK":
                    obs, info = self._finish("stuck")
                else:
                    obs, info = self._advance(outcome)
                # _advance's info is the next decision's. The battle's last decision goes with it
                # for the logs: else no knockout, catching throw or wipe's faint is ever counted.
                # So do how the battle ended, and whether a ball could be thrown in it.
                info.update({k: last[k] for k in ("pick", "move", "pp_before", "events", "fainted_strengths")},
                            battle_outcome=outcome, catch_chance=chance)
            else:
                info["decision"] = "battle"
        reward, self.door = reward + self.door, 0.0
        if self.end in ("no_badge", "over_cap"):
            reward += NO_BADGE_REWARD
        if not self.end and self.decisions >= self.max_decisions:
            obs, info = self._finish("budget")
        # A restart that fails in the action it resumed, or before the run's next battle, can't
        # resume: one saved inside a mend's heal trip fails in the action after the mend.
        if (self.end == "route_error" and self.restart
                and (self.runner.at == self.restart_at or len(self.battles) <= 1)):
            self._drop_restart(os.path.join(self.restart_dir, self.restart + ".json"))
        terminated = self.end in ("badge", "wipe", "no_badge", "over_cap")
        truncated = self.end in ("budget", "stuck", "route_error")
        reward += self.gamma * (0.0 if terminated else self.phi) - phi
        self.ret += reward
        if self.end:
            info.update(end=self.end, outcome=self.end, decisions=self.decisions, battles=self.battles, run_return=self.ret,
                        route_step=self.runner.at, route_steps=len(self.runner.route), heals=self.runner.heals,
                        caught=len(self.run.caught_lines), dead=len(self.run.dead), routes=dict(self.run.routes),
                        location=tuple(gen4.read_location(self.nds)[:3]), state=self.start,
                        boss_fights=sum(b["trainer"] in BOSSES for b in self.battles),
                        boss_parties=[b["party"] for b in self.battles if "party" in b],
                        team=float(np.mean(self.team)) if self.team else 0.0, end_battle=self.last_battle,
                        balls_left=sum(n for _, n in gen4.read_bag(self.nds)["balls"]), **self._caught_at_end(),
                        deaths=[d for b in self.battles for d in b.get("died", ())])
        self._show_run(obs, info)
        return obs, reward, terminated, truncated, info

    def _death_log(self, died) -> list:
        """The Pokémon that just died, for the logs: the route step, each one's species and level, and
        what it was fighting: the trainer's name or "wild", and the foe in front at the battle's end."""
        snap = self.battle.snap
        foe = snap.enemy[snap.enemy_active or 0]
        against = romdata.trainer_name(self.trainer) if self.trainer else "wild"
        return [[self.runner.at, romdata.species_name(m.species), m.level, against,
                 romdata.species_name(foe.species), foe.level] for m in died]

    def _party_log(self) -> list:
        """The party of the battle that just ended, for the logs: each Pokémon's species, level,
        and whether it was caught on this run or is the starter."""
        return [[romdata.species_name(m.species), m.level,
                 "caught" if nuzlocke.line_of(m.species) in self.run.caught_lines else "starter"]
                for m in self.battle.snap.player]

    def _caught_at_end(self) -> dict:
        """For the logs as the run ends: the Pokémon caught on it still alive, and the highest
        level any of them reached, dead or alive (0 if none was caught)."""
        mons = gen4.read_party(self.nds) + [gen4.decode_mon(scenario.encode_mon(m))
                                             for m in scenario.read_box_data(self.nds).values()]
        caught = [m for m in mons if nuzlocke.line_of(m.species) in self.run.caught_lines]
        return {"caught_alive": sum(m.pid not in self.run.dead for m in caught),
                "caught_level": max((m.level for m in caught), default=0)}
