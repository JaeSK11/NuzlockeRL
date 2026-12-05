"""A whole run as one episode (run_env.py, route.py), and the pieces it rests on.
Run: ~/venvs/nuzlockerl/bin/python -m pytest -q tests/test_run_env.py"""
import os
import sys
import numpy as np
import pytest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import gen4

ROM = os.environ.get("NUZLOCKERL_ROM", os.path.join(ROOT, "roms/plat-kaizo-nightmare-update-final.nds"))
CHOICE = os.path.join(ROOT, "states/milestones/01_starter_choice.state")
FAINTED = os.path.join(ROOT, "states/fixtures/oreburgh_pokecenter_fainted.state")
ENTRANCE = os.path.join(ROOT, "states/fixtures/route202_entrance.state")
needs_choice = pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(CHOICE)),
                                  reason="needs the ROM and milestone 01_starter_choice (scripts/make_milestones.py)")
needs_entrance = pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(ENTRANCE)),
                                    reason="needs the Route 202 fixture (scripts/make_milestones.py)")


def first_move(info):
    """The first action allowed; at a bag choice none, so the bag stays as it is."""
    if info.get("decision") in ("candy", "hold"):
        import battle_env
        return battle_env.BAG_DONE
    return next(a for a in range(len(info["action_mask"])) if info["action_mask"][a])


def lone_turtwig(tmp_path, level=7, hp=None, species=387, moves=None, exp=None, balls=0):
    """The Route 202 fixture with a lone Turtwig, as a run brings it there, and the route's wild
    encounters back on (the milestone script turns them off). `species`, `moves` and `exp` set
    another Pokémon in its place; `balls` puts that many Poké Balls first in the bag."""
    import random
    import pynds
    import romdata as R
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(ENTRANCE)
    nds.tick(2)
    mon = scenario.build_mon(species, level, moves or R.default_moves(species, level), ivs=15,
                             trainer=scenario.Trainer.from_mon(scenario.read_party_data(nds)[0]), rng=random.Random(0))
    if hp is not None:
        mon["hp"] = hp
    if exp is not None:
        mon["exp"] = exp
    scenario.write_party(nds, [mon])
    nds.memory.write_u32(False, gen4.resolve(nds)["_version"] + scenario.ENCOUNTER_OFFSET, R.encounters_for_map(343).grass_rate)
    if balls:
        pocket = gen4.resolve(nds)["bag"] + 4 * sum(n for _, n in gen4.BAG_POCKETS[:6])
        nds.memory.write_u16(False, pocket, 4)                          # item 4, the Poké Ball
        nds.memory.write_u16(False, pocket + 2, balls)
    path = str(tmp_path / "lone_turtwig.state")
    nds.save_state_to_file(path)
    return path


# No level caps, so a party far over Roark's cap still plays: tests of the route, not the cap.
def no_caps():
    import nuzlocke
    return nuzlocke.Rules(level_caps=())


def take_all(env, info):
    """Answer each PC choice with "take along", the lead with the party's first, and each bag
    choice with none, so the party stays as it is."""
    while info["decision"] in ("pc", "lead", "candy", "hold"):
        _, _, _, _, info = env.step(first_move(info))                   # run_env.PC_TAKE, or the first leads
    return info


def play_out(env, info):
    done = False
    while not done:
        obs, reward, term, trunc, info = env.step(first_move(info))
        done = term or trunc
    return info


@needs_choice
def test_a_restart_saved_on_another_route_is_dropped(tmp_path):
    """Route actions move when the route changes; a restart whose action is no longer at its
    step would resume the wrong part of the route."""
    import json
    import shutil
    import run_env as RE
    meta = {"at": 3, "sub": 0, "action": repr(("walk", (0, 0))), "starter": 387, "trainers_beaten": [],
            "run": {"routes": {}, "caught_lines": [], "dead": [], "beaten": []}}
    (tmp_path / "003_old.json").write_text(json.dumps(meta))
    shutil.copy(CHOICE, tmp_path / "003_old.state")
    env = RE.RunEnv(restart_dir=str(tmp_path), restart_share=1.0)
    obs, info = env.reset(seed=0)
    assert not info["restart"] and info["decision"] == "starter"
    assert not list(tmp_path.glob("003_old.*"))


SCHOOL = os.path.join(ROOT, "states/milestones/08_jubilife_school_parcel.state")


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(SCHOOL)), reason="needs milestone 08 (scripts/make_milestones.py)")
def test_a_hurt_party_heals_before_a_clown(tmp_path):
    """Jubilife's Pokémon Center during the Pokétch campaign: a party with any damage goes to heal
    before the next clown, and one with none goes straight on."""
    import pynds
    import route
    import run_env as RE
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(SCHOOL)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    party[0]["hp"] = 1
    scenario.write_party(nds, party)
    path = str(tmp_path / "hurt.state")
    nds.save_state_to_file(path)
    campaign = [("exit", 3), ("walk", (174, 776)), ("text", "yes"), ("mend", route.JUBILIFE_HEAL), ("mend", route.JUBILIFE_HEAL)]
    env = RE.RunEnv(start_state=path, route_actions=campaign)
    take_all(env, env.reset(seed=0)[1])
    assert env.end == "no_badge" and env.runner.heals == 1           # the second mend found nothing to heal
    assert gen4.read_location(env.nds).map_id == 3
    assert all(m.hp == m.max_hp for m in gen4.read_party(env.nds))


def hurt_state(tmp_path, start):
    import pynds
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(start)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    party[0]["hp"] = 1
    scenario.write_party(nds, party)
    path = str(tmp_path / "hurt.state")
    nds.save_state_to_file(path)
    return path


@pytest.mark.parametrize("start, trip, back_in", [
    ("states/walk/start/344_route_203.state", "ROUTE203_HEAL", 3),     # Route 203 to Jubilife's Pokémon Center
    ("states/walk/start/258_oreburgh_gate.state", "GATE_HEAL", 258),   # the gate, by Route 203, and back
    ("states/walk/start/199_oreburgh_mine_b2f.state", "MINE_HEAL", 199),  # the mine to Oreburgh's, and back
])
def test_a_heal_trip_heals_and_comes_back(tmp_path, start, trip, back_in):
    import route
    import run_env as RE
    start = os.path.join(ROOT, start)
    if not (os.path.exists(ROM) and os.path.exists(start)):
        pytest.skip("needs the map start states (scripts/make_milestones.py)")
    env = RE.RunEnv(start_state=hurt_state(tmp_path, start), route_actions=[("mend", getattr(route, trip))])
    obs, info = env.reset(seed=0)
    if not env.end:                                                   # wild battles on the way (the mine's)
        play_out(env, info)
    assert env.end == "no_badge" and env.runner.heals == 1
    assert gen4.read_location(env.nds).map_id == back_in
    party = gen4.read_party(env.nds)
    assert party[0].hp > 1                                            # the lead had 1 HP
    if not env.battles:                                               # else a wild battle after the nurse
        assert all(m.hp == m.max_hp for m in party)


BEFORE_ROARK = os.path.join(ROOT, "states/milestones/15_oreburgh_gym_before_roark.state")


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_before_roark_the_party_heals_and_leaves_the_pokemon_over_his_cap(tmp_path):
    """The gym's steps back to the door, Oreburgh's Pokémon Center, and the steps up again: the
    party is healed, a Pokémon over Roark's cap goes to the PC, and the player is back at Roark."""
    import pynds
    import romdata as R
    import route
    import run_env as RE
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(BEFORE_ROARK)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    party[0]["level"], party[0]["exp"] = 17, R.exp_for_level(party[0]["species"], 17)
    party[1]["hp"] = 1
    scenario.write_party(nds, party)
    path = str(tmp_path / "over_cap.state")
    nds.save_state_to_file(path)
    env = RE.RunEnv(start_state=path, route_actions=[route.ROUTE[-3]])        # the mend before Roark
    _, info = env.reset(seed=0)
    asked = 0
    while info["decision"] == "pc":                                         # the five under the cap
        asked += 1
        _, _, _, _, info = env.step(RE.PC_TAKE)
    assert info["decision"] == "lead"
    take_all(env, env.step(0)[4])                                           # the bag stays as it is
    assert asked == 5 and env.end == "no_badge" and env.runner.heals == 1
    assert gen4.read_location(env.nds).map_id == 47 and gen4.read_player_tile(env.nds)[:2] == (5, 4)
    left = gen4.read_party(env.nds)
    assert len(left) == 5 and all(m.level <= 16 and m.hp == m.max_hp for m in left)
    assert party[0].pid in [m.pid for m in gen4.read_box(env.nds, 0) if m]


def test_the_cap_end_and_the_team_score():
    """past_cap: no living Pokémon at or under the cap. team_score: over those at or under it,
    TEAM_SCORE x level / cap, and CATCH_REWARD for each caught on the run."""
    import run_env as RE
    assert RE.past_cap([(17, False), (20, True)], 16) and not RE.past_cap([(17, False), (16, True)], 16)
    assert not RE.past_cap([], 16) and not RE.past_cap([(17, False)], None)       # no party yet; no cap left
    team = [(8, False), (16, True), (17, True)]                                     # over the cap counts nothing
    assert RE.team_score(team, 16) == pytest.approx(RE.TEAM_SCORE * 1.5 + RE.CATCH_REWARD)
    assert RE.team_score(team, None) == 0


def test_the_door_reward_pays_by_level_for_each_pokemon_at_or_under_the_cap():
    """§76: DOOR_REWARD x level / cap for each, so a Pokémon at the cap pays it all."""
    import run_env as RE
    assert RE.door_reward([16, 8], 16) == pytest.approx(RE.DOOR_REWARD * 1.5)
    assert RE.door_reward([17], 16) == 0 and RE.door_reward([16], None) == 0


def test_the_pc_rules():
    """pc_options: (may take along, may leave in the PC) for the k-th living Pokémon."""
    import run_env as RE
    assert RE.pc_options([10], 0, [], None) == (True, False)                # a party never runs empty
    assert RE.pc_options([10, 12], 0, [], None) == (True, True)
    assert RE.pc_options([10, 12], 1, [False], None) == (True, False)
    assert RE.pc_options([10] * 7, 6, [True] * 6, None) == (False, True)    # six at most
    assert RE.pc_options([24, 10], 0, [], 16) == (False, True)              # over the cap: to the PC
    assert RE.pc_options([10, 24], 0, [], 16) == (True, False)              # the one under it comes along
    assert RE.pc_options([10, 24], 1, [True], 16) == (False, True)
    assert RE.pc_options([24], 0, [], 16) == (True, False)                  # none meets the cap: Roark turns it down


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_a_pokemon_taken_out_of_the_pc_is_the_one_put_in():
    """pc_swap's withdraw rebuilds the party struct from the box's 136 bytes: the level from EXP,
    the stats from the hack's tables. It must match what the game had computed."""
    import pynds
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(BEFORE_ROARK)
    nds.tick(2)
    party = gen4.read_party(nds)
    assert scenario.pc_swap(nds, [0, 2]) == [(0, 0), (0, 1)]
    assert sorted(scenario.read_box_data(nds)) == [(0, 0), (0, 1)]
    assert scenario.pc_swap(nds, [], [(0, 1)]) == []
    after = gen4.read_party(nds)
    assert [m.pid for m in after] == [party[k].pid for k in (1, 3, 4, 5, 2)]
    back, before = after[-1], party[2]
    assert back.checksum_ok and (back.level, back.max_hp, back.stats, back.moves) == (
        before.level, before.max_hp, before.stats, before.moves)
    assert back.hp == back.max_hp and sorted(scenario.read_box_data(nds)) == [(0, 0)]


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_before_roark_a_lone_pokemon_over_his_cap_stays_and_the_agent_picks_from_the_pc(tmp_path):
    """The cap is a hard rule: the Pokémon over it can't come along while one under it can. The
    agent picks which of the PC's Pokémon come out; it sees them and the cap."""
    import pynds
    import battle_env as BE
    import romdata as R
    import route
    import run_env as RE
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(BEFORE_ROARK)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    party[0]["level"], party[0]["exp"] = 17, R.exp_for_level(party[0]["species"], 17)
    scenario.write_party(nds, party)
    scenario.deposit(nds, [1, 2, 3, 4, 5])
    path = str(tmp_path / "lone_over_cap.state")
    nds.save_state_to_file(path)
    env = RE.RunEnv(start_state=path, route_actions=[route.ROUTE[-3]])
    obs, info = env.reset(seed=0)
    assert info["decision"] == "pc"
    assert obs[BE.OBS_SLICES["pc_asked"]].tolist() == [0] * 6 + [1] + [0] * 5      # the PC's first
    assert obs[BE.OBS_SLICES["level_cap"]][0] == pytest.approx(0.16)
    assert [obs[BE.OBS_SLICES[f"box{i}.alive"]][0] for i in range(6)] == [1] * 5 + [0]
    asked = 0
    for action in (RE.PC_LEAVE,) + (RE.PC_TAKE,) * 4:
        asked += 1
        _, _, _, _, info = env.step(action)
        if info["decision"] != "pc":
            break
    assert asked == 5 and info["decision"] == "lead"
    take_all(env, env.step(0)[4])                                           # the first of the four leads
    assert env.end == "no_badge"
    team = gen4.read_party(env.nds)
    assert [m.pid for m in team] == [party[k].pid for k in (2, 3, 4, 5)]
    assert all(m.level <= 16 and m.hp == m.max_hp and m.checksum_ok for m in team)
    assert {party[0].pid, party[1].pid} <= {m.pid for m in gen4.read_box(env.nds, 0) if m}


def fainted_with_level(tmp_path, k, level):
    """The fainted fixture with its k-th Pokémon at `level`."""
    import pynds
    import romdata as R
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(FAINTED)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    party[k]["level"], party[k]["exp"] = level, R.exp_for_level(party[k]["species"], level)
    scenario.write_party(nds, party)
    path = str(tmp_path / "fainted_with_level.state")
    nds.save_state_to_file(path)
    return path


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(FAINTED)), reason="needs the fainted fixture (scripts/make_milestones.py)")
def test_a_fainted_pokemon_stays_in_the_pc_and_is_never_offered():
    import run_env as RE
    env = RE.RunEnv(start_state=FAINTED, route_actions=[("heal",), ("heal",)])
    _, info = env.reset(seed=0)
    asked = leads = 0
    while info["decision"] in ("pc", "lead", "candy", "hold"):
        asked += info["decision"] == "pc"
        leads += info["decision"] == "lead"
        _, _, _, _, info = env.step(first_move(info))                   # take along; the first leads; no item
    assert (asked, leads) == (10, 2) and env.runner.heals == 2          # five living, twice
    box = [m for m in gen4.read_box(env.nds, 0) if m]
    assert len(box) == 1 and box[0].pid in env.run.dead
    assert len(gen4.read_party(env.nds)) == 5


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(FAINTED)), reason="needs the fainted fixture (scripts/make_milestones.py)")
def test_after_the_pc_choice_the_agent_picks_the_lead():
    """After the take-along choices, the agent picks which of the new party leads: it moves to
    the front, and the others keep their order."""
    import battle_env as BE
    import run_env as RE
    env = RE.RunEnv(start_state=FAINTED, route_actions=[("heal",)])
    _, info = env.reset(seed=0)
    living = [m for m in gen4.read_party(env.nds) if m.hp > 0]
    while info["decision"] == "pc":
        obs, _, _, _, info = env.step(RE.PC_TAKE)
    assert info["decision"] == "lead" and info["action_mask"].tolist() == [True] * 5 + [False] * 6
    assert obs[BE.OBS_SLICES["lead"]][0] == 1
    assert obs[BE.OBS_SLICES["party3.level"]][0] == pytest.approx(living[3].level / 100)
    _, _, _, _, info = env.step(3)
    assert info["pick"] == "lead_changed"
    take_all(env, info)
    assert env.end == "no_badge"
    order = [m.pid for m in gen4.read_party(env.nds)]
    assert order == [living[k].pid for k in (3, 0, 1, 2, 4)]
    assert all(m.hp == m.max_hp for m in gen4.read_party(env.nds))


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(FAINTED)), reason="needs the fainted fixture (scripts/make_milestones.py)")
def test_after_the_nurse_the_agent_uses_rare_candies_and_gives_held_items(tmp_path):
    """The bag after a heal, worked by its menus (bag.py): a Rare Candy for each party Pokémon the
    agent picks until it stops, then each held item for the one it picks, or for none. The
    Lucario, second after the PC choice, is under the cap, so a candy is allowed for it."""
    import battle_env as BE
    import route
    import run_env as RE
    env = RE.RunEnv(start_state=fainted_with_level(tmp_path, 2, 12), route_actions=[("heal",)])
    _, info = env.reset(seed=0)
    while info["decision"] in ("pc", "lead"):
        _, _, _, _, info = env.step(0)
    before = gen4.read_party(env.nds)
    assert info["decision"] == "candy" and info["action_mask"][BE.BAG_DONE]
    assert route.bag_count(env.nds, BE.RARE_CANDY) == 10
    obs, _, _, _, info = env.step(1)
    assert info["pick"] == "candy_starter" and info["decision"] == "candy"     # not caught on this run
    assert obs[BE.OBS_SLICES["candy"]][0] == 1 and obs[BE.OBS_SLICES["candies_left"]][0] == pytest.approx(0.9)
    obs, _, _, _, info = env.step(BE.BAG_DONE)
    assert info["pick"] == "candy_none" and info["decision"] == "hold"
    assert obs[BE.OBS_SLICES["hold"]].tolist() == [1, 0]                    # the Chilan Berry
    obs, _, _, _, info = env.step(0)
    assert info["pick"] == "hold_used" and obs[BE.OBS_SLICES["hold"]].tolist() == [0, 1]   # the White Herb
    assert obs[BE.OBS_SLICES["party_items"]][:2].tolist() == [1, 0]         # the lead holds the berry
    env.step(BE.BAG_DONE)
    assert env.end == "no_badge"
    after = gen4.read_party(env.nds)
    assert after[1].level == before[1].level + 1 and after[0].item == BE.HOLD_ITEMS[0]
    assert route.bag_count(env.nds, BE.RARE_CANDY) == 9 and route.bag_count(env.nds, BE.HOLD_ITEMS[1]) == 1


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(FAINTED)), reason="needs the fainted fixture (scripts/make_milestones.py)")
def test_after_the_nurse_a_sticky_barb_comes_off(tmp_path):
    """A Sticky Barb hurts its holder every turn. Jonathon's Onix gives one to a Pokémon that hits it
    with a contact move, and holding it, no Monferno beat Darius in 37 replays (PROGRESS §72). A
    player takes it off, so the heal does, through the party menu."""
    import battle_env as BE
    import pynds
    import route
    import run_env as RE
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(FAINTED)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    k = next(i for i, m in enumerate(party) if m["hp"] > 0)
    party[k]["item"] = route.STICKY_BARB
    scenario.write_party(nds, party)
    path = str(tmp_path / "barbed.state")
    nds.save_state_to_file(path)
    env = RE.RunEnv(start_state=path, route_actions=[("heal",)])
    _, info = env.reset(seed=0)
    while not env.end:
        _, _, _, _, info = env.step(BE.BAG_DONE if info["decision"] in ("candy", "hold") else 0)
    assert env.runner.heals == 1 and env.end == "no_badge"
    assert all(m.item != route.STICKY_BARB for m in gen4.read_party(env.nds))
    assert route.bag_count(env.nds, route.STICKY_BARB) == 1


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(FAINTED)), reason="needs the fainted fixture (scripts/make_milestones.py)")
def test_no_rare_candy_takes_a_pokemon_past_the_cap(tmp_path):
    """The fixture's living Pokémon are at Roark's cap of 16 or over it, but one at 15."""
    import run_env as RE
    env = RE.RunEnv(start_state=fainted_with_level(tmp_path, 3, 15), route_actions=[("heal",)])
    _, info = env.reset(seed=0)
    while info["decision"] in ("pc", "lead"):
        _, _, _, _, info = env.step(0)
    levels = [m.level for m in gen4.read_party(env.nds)]
    assert info["decision"] == "candy" and levels == [17, 16, 15, 16, 16]
    assert info["action_mask"][:len(levels)].tolist() == [False, False, True, False, False]


@needs_entrance
def test_grinding_fights_wild_battles_until_the_level(tmp_path):
    import route
    import run_env as RE
    env = RE.RunEnv(start_state=lone_turtwig(tmp_path), route_actions=[("grind", 8, route.ROUTE202_GRASS, route.SANDGEM_HEAL)])
    obs, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.trainer == 0          # a wild battle in the grass
    info = play_out(env, info)
    assert info["end"] == "no_badge"                                  # the route (one grind) played to its end
    assert [m.level for m in gen4.read_party(env.nds)] == [8]
    assert info["battles"] and all(b["trainer"] == 0 and b["outcome"] in ("WON", "CAUGHT", "FLED") for b in info["battles"])
    turtwig = gen4.read_party(env.nds)[0]
    assert turtwig.hp == turtwig.max_hp                               # healed after the last battle too: Tristan is next


@needs_entrance
def test_grinding_goes_on_until_every_party_pokemon_has_the_level(tmp_path):
    """A Pokémon over the level doesn't end the grind while another is under it. The grind
    stopped at the first to reach the level, so a caught Pokémon met the route's trainers far
    under them."""
    import random
    import pynds
    import romdata as R
    import route
    import run_env as RE
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(lone_turtwig(tmp_path, level=29, species=130, exp=R.exp_for_level(130, 30) - 1))
    nds.tick(2)                                                       # a Gyarados one win from 30
    party = scenario.read_party_data(nds)
    party.append(scenario.build_mon(445, 31, R.default_moves(445, 31), ivs=15,
                                    trainer=scenario.Trainer.from_mon(party[0]), rng=random.Random(0)))
    scenario.write_party(nds, party)
    path = str(tmp_path / "under_and_over.state")
    nds.save_state_to_file(path)
    env = RE.RunEnv(start_state=path, route_actions=[("grind", 30, route.ROUTE202_GRASS, route.SANDGEM_HEAL)],
                    rules=no_caps())
    obs, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.trainer == 0          # Garchomp is over 30, Gyarados isn't
    info = play_out(env, info)
    assert info["end"] == "no_badge"
    assert [m.level for m in gen4.read_party(env.nds)] == [30, 31]


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_past_darius_the_party_trains_to_roarks_cap_in_the_mine(tmp_path):
    """From Roark's tile, the gym's trainers beaten: back out to Oreburgh Mine, where the one
    under his cap fights the wild battles until it is at his cap, with the one over it kept in
    the party (§74), and back up to him. The last Center before him leaves the one over it in
    the PC."""
    import pynds
    import romdata as R
    import route
    import run_env as RE
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(BEFORE_ROARK)
    nds.tick(2)
    garchomp, gyarados = scenario.read_party_data(nds)[:2]
    gyarados["level"], gyarados["exp"] = 15, R.exp_for_level(gyarados["species"], 16) - 1   # one win from the cap
    garchomp["level"], garchomp["exp"] = 20, R.exp_for_level(garchomp["species"], 20)
    scenario.write_party(nds, [gyarados, garchomp])
    path = str(tmp_path / "under_cap.state")
    nds.save_state_to_file(path)
    k = route.ROUTE.index(("grind", route.ROARK_CAP, route.MINE_FLOOR, route.MINE_B1F_TRIP))
    env = RE.RunEnv(start_state=path, route_actions=route.ROUTE[k - 4:-2])    # the steps back to the mend before Roark
    obs, info = env.reset(seed=0)
    info = take_all(env, info)                                          # the bag stays as it is
    assert info["decision"] == "battle" and gen4.read_location(env.nds).map_id == 198
    assert [m.species for m in gen4.read_party(env.nds)] == [gyarados["species"], garchomp["species"]]
    info = play_out(env, info)
    assert info["end"] == "no_badge" and env.runner.heals >= 1
    assert gen4.read_location(env.nds).map_id == 47 and gen4.read_player_tile(env.nds)[:2] == (5, 4)
    assert all(b["trainer"] == 0 for b in info["battles"])
    party = gen4.read_party(env.nds)
    assert [(m.species, m.level) for m in party] == [(gyarados["species"], 16)] and party[0].hp == party[0].max_hp


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_roarks_battle_logs_its_party():
    """Each boss battle records its party for the logs: species, level, and caught or starter."""
    import romdata as R
    import route
    import run_env as RE
    env = RE.RunEnv(start_state=BEFORE_ROARK, route_actions=route.ROUTE[-2:])        # talk to Roark, and yes
    _, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.trainer == route.ROARK
    party = gen4.read_party(env.nds)
    env.run.caught(party[1].species)                                    # as if the second had been caught
    info = play_out(env, info)
    assert info["boss_fights"] == 1 and info["end"] in ("badge", "wipe")
    (logged,) = info["boss_parties"]
    assert [kind for _, _, kind in logged] == ["starter", "caught"] + ["starter"] * (len(party) - 2)
    assert [name for name, _, _ in logged] == [R.species_name(m.species) for m in party]
    assert all(level >= m.level for (_, level, _), m in zip(logged, party))
    balls = sum(n for _, n in gen4.read_bag(env.nds)["balls"])
    assert (info["end_battle"], info["caught"], info["balls_left"]) == ("Roark", 1, balls)   # for the end logs


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_roarks_battle_pays_the_door_reward_with_the_decision_before_it(tmp_path, monkeypatch):
    """§76, the user's call: as Roark's battle starts, DOOR_REWARD for the party he took, paid
    with the decision that led there (here the last Center's bag choice) and never taken back.
    A run that starts at his battle, as a restart there does, gets none."""
    import pynds
    import romdata as R
    import route
    import run_env as RE
    import scenario
    monkeypatch.setattr(RE, "DOOR_REWARD", 1e6)                        # far above any other reward
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(BEFORE_ROARK)
    nds.tick(2)
    party = scenario.read_party_data(nds)
    party[0]["level"], party[0]["exp"] = 17, R.exp_for_level(party[0]["species"], 17)
    scenario.write_party(nds, party)
    path = str(tmp_path / "over_cap.state")
    nds.save_state_to_file(path)
    env = RE.RunEnv(start_state=path, route_actions=[route.ROUTE[-3]] + route.ROUTE[-2:])
    _, info = env.reset(seed=0)
    rewards = []
    while info["decision"] != "battle":                                 # the PC, the lead and the bag
        _, reward, _, _, info = env.step(first_move(info))
        rewards.append(reward)
    assert env.trainer == route.ROARK
    levels = [m.level for m in gen4.read_party(env.nds)]
    assert len(levels) == 5 and max(levels) <= 16                       # the one over his cap is in the PC
    assert rewards[-1] == pytest.approx(RE.door_reward(levels, 16), rel=1e-4)
    assert all(abs(r) < 1e4 for r in rewards[:-1])
    _, reward, _, _, info = env.step(first_move(info))
    assert abs(reward) < 1e4                                            # paid once
    env = RE.RunEnv(start_state=BEFORE_ROARK, route_actions=route.ROUTE[-2:])
    _, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.trainer == route.ROARK
    _, reward, _, _, info = env.step(first_move(info))
    assert abs(reward) < 1e4


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(BEFORE_ROARK)), reason="needs milestone 15 (scripts/make_milestones.py)")
def test_a_sign_walked_into_is_read_and_the_walk_goes_on():
    """A party hurt in the gym goes to heal as soon as it enters the mine: out by the west door
    it came in by, then one step up to the signboard above it, which opens its text. The walk
    to the Pokémon Center ended there, as a story scene, in 5 of runs12's first 8 runs."""
    import route
    import run_env as RE
    k = route.ROUTE.index(("grind", route.ROARK_CAP, route.MINE_FLOOR, route.MINE_B1F_TRIP))
    env = RE.RunEnv(start_state=BEFORE_ROARK, route_actions=route.ROUTE[k - 4:k - 1] + [("exit", 45), ("exit", 48)])
    obs, info = env.reset(seed=0)
    assert env.end == "no_badge" and "error" not in info
    assert gen4.read_location(env.nds).map_id == 48 and gen4.field_task(env.nds) == 0


@needs_entrance
def test_a_restart_in_a_walk_heals_after_its_battle(tmp_path):
    """A restart plays its saved battle, then the walk it interrupted from the walk's start. A
    party left under half its HP goes on the walk's heal trip first, as the walk does after its
    own battles: without it, a restart walked on hurt into the route's next trainer."""
    import route
    import run_env as RE
    walks = [("walk", tile, route.SANDGEM_HEAL) for tile in route.ROUTE202_GRASS * 20]
    start = lone_turtwig(tmp_path, level=30, hp=30)                   # under half its HP, and sure to win
    saves = tmp_path / "restarts"
    saves.mkdir()
    env = RE.RunEnv(start_state=start, route_actions=walks, restart_dir=str(saves), rules=no_caps())
    obs, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.trainer == 0 and len(list(saves.glob("*.json"))) == 1
    env = RE.RunEnv(start_state=start, route_actions=walks, restart_dir=str(saves), restart_share=1.0, rules=no_caps())
    obs, info = env.reset(seed=0)
    assert info["restart"] and env.runner.heals == 0
    while len(env.battles) == 0:
        obs, reward, term, trunc, info = env.step(first_move(info))
    assert env.runner.heals == 1                                      # the saved battle, then Sandgem's nurse


@needs_entrance
def test_a_heal_trip_after_tristan_goes_around_natalie(tmp_path):
    """The walk up from the grind's grass meets Tristan. The heal trip after him, from north of
    Route 202's first ledge, goes back by the grass: SANDGEM_HEAL's way from there crosses
    Natalie's sight, so she was fought hurt on the way to heal."""
    import route
    import run_env as RE
    acts = [("walk", route.ROUTE202_GRASS[0]), ("walk", (170, 815)), ("mend", route.ROUTE202_HEAL)]
    env = RE.RunEnv(start_state=lone_turtwig(tmp_path, level=30, hp=60), route_actions=acts, rules=no_caps())
    obs, info = env.reset(seed=0)
    info = play_out(env, info)
    assert env.runner.heals == 1 and info["end"] == "no_badge"
    assert [b["trainer"] for b in info["battles"] if b["trainer"]] == [1]   # Tristan on the walk, then no Natalie


@needs_entrance
def test_a_run_that_ends_without_the_badge_is_paid_as_a_loss(tmp_path, monkeypatch):
    import route
    import run_env as RE
    monkeypatch.setattr(RE, "NO_BADGE_REWARD", -1000.0)               # far below any battle's reward
    env = RE.RunEnv(start_state=lone_turtwig(tmp_path), route_actions=[("grind", 8, route.ROUTE202_GRASS, route.SANDGEM_HEAL)])
    obs, info = env.reset(seed=0)
    rewards, done = [], False
    while not done:
        obs, reward, term, trunc, info = env.step(first_move(info))
        rewards.append(reward)
        done = term or trunc
    assert info["end"] == "no_badge" and rewards[-1] < -900 and all(r > -900 for r in rewards[:-1])
    assert (info["state"], info["boss_fights"], info["caught_alive"], info["caught_level"]) == ("fresh", 0, 0, 0)
    assert info["team"] == 1                                            # the Turtwig, under the cap throughout
    assert info["run_return"] == pytest.approx(sum(rewards))


@needs_entrance
def test_a_lone_pokemon_past_the_cap_ends_the_run(tmp_path, monkeypatch):
    """With no living Pokémon left at or under Roark's cap he would turn down every party, so
    the run ends as it passes the cap, paid as a run without the badge. The team score takes
    back what the Pokémon had earned at the cap."""
    import romdata as R
    import route
    import run_env as RE
    monkeypatch.setattr(RE, "NO_BADGE_REWARD", -1000.0)
    start = lone_turtwig(tmp_path, level=16, exp=R.exp_for_level(387, 17) - 1)
    env = RE.RunEnv(start_state=start, route_actions=[("grind", 18, route.ROUTE202_GRASS, route.SANDGEM_HEAL)])
    obs, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.phi == pytest.approx(RE.TEAM_SCORE)   # at the cap: worth a catch
    rewards, done = [], False
    while not done:
        obs, reward, term, trunc, info = env.step(first_move(info))
        rewards.append(reward)
        done = term or trunc
    assert info["end"] == "over_cap" and term and len(env.battles) == 1
    assert gen4.read_party(env.nds)[0].level == 17
    assert rewards[-1] < -1000 - RE.TEAM_SCORE + 10 and all(r > -1 for r in rewards[:-1])
    assert info["run_return"] == pytest.approx(sum(rewards))


@needs_entrance
def test_a_restart_with_no_pokemon_under_the_cap_is_dropped(tmp_path, monkeypatch):
    """Restart states saved before the cap end (runs12's) can hold a run already over the cap:
    one picked is dropped, and the run starts fresh."""
    import route
    import run_env as RE
    start, restarts = lone_turtwig(tmp_path, level=17), tmp_path / "restarts"
    grind = [("grind", 18, route.ROUTE202_GRASS, route.SANDGEM_HEAL)]
    monkeypatch.setattr(RE, "past_cap", lambda team, cap: False)        # as runs were before the cap end
    RE.RunEnv(start_state=start, route_actions=grind, restart_dir=str(restarts)).reset(seed=0)
    assert len(list(restarts.glob("*.json"))) == 1
    monkeypatch.undo()
    env = RE.RunEnv(start_state=start, route_actions=grind, restart_dir=str(restarts), restart_share=1.0)
    env.reset(seed=0)
    assert env.start == "fresh" and not list(restarts.iterdir())
    assert env.end == "over_cap"                                        # the fresh start is over the cap too


@needs_entrance
def test_a_catch_is_paid_and_the_rules_mask_a_second_one_on_the_route(tmp_path, monkeypatch):
    """The rules, not the agent, keep catches to one per route: after Route 202's first wild
    Pokémon is caught, the ball is masked in the route's next wild battle, balls or not."""
    import battle_env as BE
    import route
    import run_env as RE
    monkeypatch.setattr(RE, "CATCH_REWARD", 1000.0)                  # far above any battle's reward
    env = RE.RunEnv(start_state=lone_turtwig(tmp_path, balls=5), route_actions=[("grind", 8, route.ROUTE202_GRASS, route.SANDGEM_HEAL)])
    obs, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.trainer == 0 and env.battle.catch_allowed
    off = 4 * sum(n for _, n in gen4.BAG_POCKETS[:6])                 # the Poké Balls pocket
    for bag in ("bag", "bagBattle"):                                  # five Master Balls (item 1), first in it
        env.nds.memory.write_u16(False, env.battle.addrs[bag] + off, 1)
        env.nds.memory.write_u16(False, env.battle.addrs[bag] + off + 2, 5)
    phi = env.phi
    assert phi == pytest.approx(RE.TEAM_SCORE * 7 / 16)                # the Turtwig, level 7 of Roark's 16
    obs, reward, term, trunc, info = env.step(BE.BALL_ACTION)
    caught = gen4.read_party(env.nds)[1]                                # second in the party
    assert env.phi == pytest.approx(RE.TEAM_SCORE * (7 + caught.level) / 16 + 1000.0)   # the catch joins the team score
    assert env.battles[-1]["outcome"] == "CAUGHT" and reward == pytest.approx(env.gamma * env.phi - phi)
    assert (info["pick"], info["battle_outcome"], info["catch_chance"]) == ("ball", "CAUGHT", True)  # the last throw is logged
    assert len(env.run.caught_lines) == 1 and "Route 202" in env.run.routes
    info = take_all(env, info)
    assert info["decision"] == "battle" and env.trainer == 0
    assert gen4.read_bag(env.nds, env.battle.addrs, from_battle=True)["balls"], "balls are left"
    assert not env.battle.catch_allowed and not info["action_mask"][BE.BALL_ACTION]
    info = play_out(env, info)
    assert info["caught_level"] >= caught.level and info["caught_alive"] == (caught.pid not in env.run.dead)


@needs_entrance
def test_a_battle_that_allows_a_catch_shows_it_and_leaves_a_tagged_restart(tmp_path):
    """The observation shows the run's state, and a battle that allows a catch leaves a restart
    state tagged for it, which catch_restart_share starts runs from."""
    import battle_env as BE
    import route
    import run_env as RE
    start, restarts = lone_turtwig(tmp_path, balls=5), tmp_path / "restarts"
    grind = [("grind", 12, route.ROUTE202_GRASS, route.SANDGEM_HEAL)]
    env = RE.RunEnv(start_state=start, route_actions=grind, restart_dir=str(restarts))
    obs, info = env.reset(seed=0)
    assert info["decision"] == "battle" and env.battle.catch_allowed and env.start == "fresh"   # Route 202's first
    assert obs[BE.OBS_SLICES["catch_allowed"]] == 1 and obs[BE.OBS_SLICES["route_progress"]] == 0
    assert obs[BE.OBS_SLICES["run_level_cap"]] == pytest.approx(0.16)    # Roark's cap
    chances = []
    while not (len(env.battles) == 1 and info["decision"] == "battle"):  # fight it, on to the next
        obs, _, term, trunc, info = env.step(first_move(info))
        assert not (term or trunc)
        if "battle_outcome" in info:
            chances.append(info["catch_chance"])
    assert chances == [True]
    assert not env.battle.catch_allowed and obs[BE.OBS_SLICES["catch_allowed"]] == 0
    tagged = sorted(p.name.endswith(RE.CATCH_TAG + ".json") for p in restarts.glob("*.json"))
    assert tagged == [False, True]

    env = RE.RunEnv(start_state=start, route_actions=grind, restart_dir=str(restarts), restart_share=1.0,
                    catch_restart_share=1.0)
    obs, info = env.reset(seed=1)
    assert info["restart"].endswith(RE.CATCH_TAG) and env.battle.catch_allowed   # the route is open again
    assert env.start == "catch_restart"
    assert obs[BE.OBS_SLICES["catch_allowed"]] == 1


def evolve_kricketot(tmp_path, moves):
    """A Kricketot one EXP short of level 10 with these four moves, played through a wild battle
    that evolves it into a Kricketune, whose level-10 move is False Swipe."""
    import route
    import romdata as R
    import run_env as RE
    start = lone_turtwig(tmp_path, level=9, species=401, moves=moves, exp=R.exp_for_level(401, 10) - 1)
    env = RE.RunEnv(start_state=start, route_actions=[("grind", 10, route.ROUTE202_GRASS, route.SANDGEM_HEAL)])
    obs, info = env.reset(seed=0)
    play_out(env, info)
    (mon,) = gen4.read_party(env.nds)
    assert mon.species == 402 and mon.level == 10
    return [R.move_name(m) for m in mon.moves]


@needs_entrance
def test_an_evolutions_fifth_move_replaces_the_weakest(tmp_path):
    """Tackle, Growl, Leer and Bite: the status moves are worth nothing, so Growl (slot 1) goes,
    where the game's first choice would be Tackle."""
    assert evolve_kricketot(tmp_path, [33, 45, 43, 44]) == ["Tackle", "False Swipe", "Leer", "Bite"]


@needs_entrance
def test_an_evolution_keeps_four_better_moves(tmp_path):
    """Four moves worth more than False Swipe: the new move is given up."""
    assert evolve_kricketot(tmp_path, [163, 2, 280, 405]) == ["Slash", "Karate Chop", "Brick Break", "Bug Buzz"]


@needs_entrance
def test_a_hurt_party_goes_to_the_pokemon_center_before_grinding(tmp_path):
    import route
    import run_env as RE
    env = RE.RunEnv(start_state=lone_turtwig(tmp_path, hp=5), route_actions=[("grind", 8, route.ROUTE202_GRASS, route.SANDGEM_HEAL)])
    obs, info = env.reset(seed=0)
    info = take_all(env, info)                                        # the bag after the nurse
    assert info["decision"] == "battle" and env.trainer == 0
    assert env.runner.heals == 1                                      # healed at Sandgem before the first wild battle
    turtwig = env.battle.snap.player[0]
    assert turtwig.hp == turtwig.max_hp


@needs_choice
def test_the_starter_is_the_first_decision_and_picks_the_ball():
    import run_env as RE
    env = RE.RunEnv()
    obs, info = env.reset(seed=0)
    assert info["decision"] == "starter" and list(np.flatnonzero(info["action_mask"])) == [0, 1, 2]
    obs, reward, term, trunc, info = env.step(1)                     # Chimchar
    assert info["decision"] == "battle" and env.trainer == 852       # Barry's first team for a Chimchar player
    assert [m.species for m in gen4.read_party(env.nds)] == [390]


@needs_choice
def test_a_run_plays_its_battles_and_ends_on_a_wipe():
    """Turtwig against Barry, then Route 201's first wild Pokémon, with the env's first allowed
    action each time: the run's rules count the route, and a loss ends the run as a wipe."""
    import romdata as R
    import run_env as RE
    env = RE.RunEnv()
    obs, info = env.reset(seed=0)
    done = False
    while not done:
        obs, reward, term, trunc, info = env.step(first_move(info))
        done = term or trunc
    assert info["battles"][0] == {"trainer": 851, "outcome": "WON", "turns": info["battles"][0]["turns"]}
    assert info["end"] == "wipe" and term and not trunc
    assert "Route 201" in info["routes"] and info["dead"] >= 1
    deaths = info["deaths"]                                            # for the logs: step, who, what it fought
    assert info["battles"][-1]["died"] == deaths and "Turtwig" in [d[1] for d in deaths]
    foe = R.species_name(env.battle.snap.enemy[0].species)
    assert all(d[0] == env.runner.at and d[3:5] == ["wild", foe] for d in deaths)


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(FAINTED)), reason="needs the fainted fixture (scripts/make_milestones.py)")
def test_a_fainted_pokemon_goes_to_the_pc_and_the_rest_are_healed():
    import pynds
    import overworld as O
    import scenario
    nds = pynds.PyNDS(ROM)
    nds.load_state_from_file(FAINTED)
    nds.tick(2)
    dead = gen4.read_party(nds)[0]
    assert dead.hp == 0
    assert scenario.deposit(nds, [0]) == [(0, 0)]
    boxed = gen4.read_box(nds, 0)[0]
    assert boxed.pid == dead.pid and boxed.checksum_ok
    assert O.talk_from(nds, None, (8, 6), "up") == "talking"
    assert O.advance_text(nds, yes=True) == "done"
    party = gen4.read_party(nds)
    assert len(party) == 5 and dead.pid not in [m.pid for m in party]
    assert all(m.hp == m.max_hp and m.checksum_ok for m in party)


@needs_choice
def test_a_run_leaves_restart_states_and_a_reset_resumes_one(tmp_path):
    import json
    import run_env as RE
    env = RE.RunEnv(restart_dir=str(tmp_path))
    obs, info = env.reset(seed=0)
    done = False
    while not done:
        obs, reward, term, trunc, info = env.step(first_move(info))
        done = term or trunc
    saved = sorted(p.name for p in tmp_path.glob("*.json"))
    assert len(saved) == len(info["battles"])                       # one per battle the run met
    barry = json.loads((tmp_path / saved[0]).read_text())
    assert barry["at"] == 0 and barry["starter"] == 387               # Barry's first battle, inside the starter's action
    for path in tmp_path.glob(saved[0].removesuffix(".json") + ".*"):  # resume from a later step
        path.unlink()
    env = RE.RunEnv(restart_dir=str(tmp_path), restart_share=1.0)
    obs, info = env.reset(seed=1)
    assert info["restart"] and info["decision"] == "battle"           # the run starts at the saved battle
    assert len(list(tmp_path.glob("*.json"))) == len(saved) - 1       # and doesn't save it again
    resumed_at = json.loads((tmp_path / (info["restart"] + ".json")).read_text())["at"]
    assert resumed_at > 0 and env.runner.at == resumed_at            # the run counts as that far from its first battle
    done = False
    while not done:
        obs, reward, term, trunc, info = env.step(first_move(info))
        done = term or trunc
    assert info["end"] in ("wipe", "badge", "no_badge")
    assert info["route_step"] >= resumed_at


@pytest.mark.skipif(not (os.path.exists(ROM) and os.path.exists(os.path.join(ROOT, "states/walk/start/199_oreburgh_mine_b2f.state"))),
                    reason="needs the map start states (scripts/make_milestones.py)")
def test_a_battle_inside_a_heal_trip_leaves_no_restart_state(tmp_path):
    """A restart resumes the route action it interrupted from that action's start, and a heal
    trip half done can't be: the mine's would exit to the floor the player is on."""
    import route
    import run_env as RE
    start = hurt_state(tmp_path, os.path.join(ROOT, "states/walk/start/199_oreburgh_mine_b2f.state"))
    restarts = tmp_path / "restarts"
    env = RE.RunEnv(start_state=start, route_actions=[("mend", route.MINE_HEAL)], restart_dir=str(restarts))
    info = take_all(env, env.reset(seed=0)[1])
    assert not env.end and info["decision"] == "battle"               # the mine's wild battle on the trip
    play_out(env, info)
    assert env.end == "no_badge" and env.battles
    assert not list(restarts.glob("*.json"))


@needs_choice
@pytest.mark.parametrize("fails", [3, 4])
def test_a_restart_that_ends_in_a_route_error_is_dropped(tmp_path, fails):
    """Restarts saved inside a heal trip before that was ruled out resume into a route error.
    One that fails in the very route action it resumed (3), or in a later one before the next
    battle (4, as after a mend that found nothing to heal), is dropped, so bad states heal away."""
    import json
    import pynds
    import route
    import run_env as RE
    import scenario
    env = RE.RunEnv(restart_dir=str(tmp_path))
    play_out(env, env.reset(seed=0)[1])
    at3 = [p for p in tmp_path.glob("003_*.json")]                    # Route 201's wild battles
    assert at3
    for p in tmp_path.glob("*.json"):
        if p not in at3[:1]:
            p.unlink()
    broken = list(route.ROUTE)
    broken[fails] = ("exit", 9999)                                     # no way there: the action fails
    meta = json.loads(at3[0].read_text())
    meta["action"] = repr(broken[3])
    at3[0].write_text(json.dumps(meta))
    nds = pynds.PyNDS(ROM)                                             # no wild battle after the resumed one
    nds.load_state_from_file(str(at3[0].with_suffix(".state")))
    nds.memory.write_u32(False, gen4.resolve(nds)["_version"] + scenario.ENCOUNTER_OFFSET, 0)
    nds.save_state_to_file(str(at3[0].with_suffix(".state")))
    env = RE.RunEnv(restart_dir=str(tmp_path), restart_share=1.0, route_actions=broken)
    obs, info = env.reset(seed=1)
    assert info["restart"] == at3[0].stem
    info = play_out(env, info)
    assert info["end"] == "route_error"                               # the battle won, the exit failed
    assert not at3[0].exists() and not at3[0].with_suffix(".state").exists()


def test_the_mine_grind_comes_before_the_gyms_trainers():
    """§69: the team trains by the mine's door before Mason and Colin, and the trip's heal has no
    cap, so the starter stays in the party; a capped heal benched it, and catches at 4 to 8 lost
    to the level-10 wild Pokémon alone."""
    import route
    k = route.ROUTE.index(("grind", 13, route.MINE_FLOOR, route.MINE_B1F_TRIP))
    assert k < route.ROUTE.index(("walk", (17, 28))) < route.ROUTE.index(("grind", route.ROARK_CAP, route.MINE_FLOOR, route.MINE_B1F_TRIP))
    assert [a for a in route.MINE_B1F_TRIP if a[0] == "heal"] == [("heal",)]


def test_only_the_last_center_before_roark_has_his_cap():
    """§74, the user's call: the grind after the gym keeps the starter too, so a catch can share
    its battles. The one heal after the gym's trainers that leaves a Pokémon over Roark's cap in
    the PC is the last, before him."""
    import route
    darius = route.ROUTE.index(("steps", route.GYM_JONATHON_TO_DARIUS))
    between = repr(route.ROUTE[darius + 1:-3])                         # the grind and its trips
    assert "('heal',)" in between and "('heal', " not in between
    assert route.ROUTE[-3][2] == route.ROARK_CAP and f"('heal', {route.ROARK_CAP})" in repr(route.ROUTE[-3])
