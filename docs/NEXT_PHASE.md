# Next phase: the PPO pilot

Written 2026-11-12 as a plan to pick up later. Steps 1 to 4, and the STUCK
question under "Before starting", were done on 2026-11-16 (PROGRESS.md §18
to §22). The pilot (step 5) started on 2026-11-16 and was restarted the same
day after a Selfdestruct bug (§23). It finished on 2026-11-17. The result and
the decision are in §24, and the next steps under
[After the pilot](#after-the-pilot).

## The question

How many decisions does masked PPO need to learn a real battle on the
emulator? The answer settles the roadmap's open question: keep training on
the emulator, or build a Python battle simulator for training and use the
emulator only to evaluate.

## What is ready

- The battle env plays moves, switches, the forced switch, and Struggle.
  See [PROGRESS.md](PROGRESS.md#14-switches-the-forced-switch-struggle-and-a-richer-observation-2026-11-12).
- `scripts/train_ppo.py` trains masked PPO over the async env pool. It
  checkpoints and resumes when rerun. On a one-move smoke battle the win rate
  went from 0.55 to 1.00 in 2,000 decisions (§15).
- The emulator is deterministic: a fixed DS clock (§16), and state loads
  that don't depend on what ran before (§17). Both matter for training, since
  every reset loads a state right after an episode ends.
- Throughput: about 7.8 decisions/s with 14 envs on an 8-core CPU, which is
  about 28,000 an hour.

## Before starting

1. **On a new machine,** run `scripts/setup_env.sh`. It applies both NooDS
   patches. Then run `pytest -q tests`, and make sure
   `test_clock_is_fixed` and `test_a_state_loads_the_same_whatever_ran_before`
   pass. A PyNDS built without the patches fails them.
2. **How STUCK counts: settled, no change.** STUCK is a truncation, so it
   bootstraps from the value of its last state. That values a STUCK like
   playing on from there, neither rewarded nor punished. Ending it as a
   terminal step with 0 reward, as this plan first said, would make a STUCK
   worth more than any loss, and the agent could learn to cause one, for
   example by switching while trapped. The fix for agent-caused STUCK is to
   mask switches while trapped and moves under Encore (roadmap step 3).
3. **Make a worker error survivable, or rule it out.** Any worker error
   stops training (`WorkerError`). Step 1 below checks every state up
   front. Optionally, let the trainer restart a failed worker and log it.
4. **A stopped run resumes.** Rerunning the same command continues from the
   last checkpoint.

## Steps

1. **Build the battle set, and check each state.** Done:

   ```bash
   ~/venvs/nuzlockerl/bin/python scripts/make_battle_set.py scripts/pilot_battles.json
   ```

   It builds `states/generated/pilot/<split>/<name>.state` from
   `scripts/pilot_battles.json`, and checks each state in a fresh env
   (`scenario.check_state`). The party gets its level-up moves. The enemy
   gets Roark's own moves and held item (ROM trainer 246), at his level:

   | Split | Party | Enemy |
   |---|---|---|
   | train | Turtwig 14, Shinx 13, Starly 13 | Bonsly 15 |
   | train | Turtwig 14, Machop 13, Budew 12 | Lileep 13 |
   | train | Turtwig 14, Shinx 13, Budew 12 | Corsola 14 |
   | train | Chimchar 14, Psyduck 13, Budew 12 | Bonsly 15 |
   | train | Chimchar 14, Geodude 13, Shinx 13 | Lileep 13 |
   | train | Chimchar 14, Machop 13, Starly 13 | Corsola 14 |
   | train | Piplup 14, Shinx 13, Budew 12 | Bonsly 15 |
   | train | Piplup 14, Machop 13, Starly 13 | Corsola 14 |
   | train | Starly 12 (weak lead), Turtwig 14, Machop 13 | Bonsly 15 |
   | train | Shinx 12 (weak lead), Piplup 14, Machop 13 | Lileep 13 |
   | held out | Turtwig 14, Machop 13, Shinx 13 | Cranidos 16 |
   | held out | Chimchar 14, Psyduck 13, Starly 13 | Gible 14 |
   | held out | Piplup 14, Geodude 13, Budew 12 | Cranidos 16 |
   | held out | Budew 12 (weak lead), Chimchar 14, Geodude 13 | Gible 14 |

   The party species come from Route 201–204 and Oreburgh Gate in the
   hack, within Roark's level cap of 16. Cranidos and Gible never appear in
   training. Shuckle is left out: its Sand Tomb traps, which the env can't
   model yet.

2. **Measure a random baseline.** Done, and measured again after the
   Selfdestruct fix with `eval_ppo.py --mode random`
   ([PROGRESS.md §24](PROGRESS.md#24-the-pilots-result-2026-11-17)). Random
   play wins 56% of the training battles but wins clean, with no faint, only
   6%, and 8% of the held-out ones. Judge the pilot by the
   clean-win rate and the return, which counts −3 per faint, more than by
   the win rate.

3. **An evaluation script.** Done. `scripts/eval_ppo.py` loads a checkpoint
   and plays `--episodes` episodes per state, with the policy sampled and
   with the most likely valid action every time:

   ```bash
   ~/venvs/nuzlockerl/bin/python scripts/eval_ppo.py --run-dir runs/pilot \
       --states states/generated/pilot/heldout/*.state --json runs/pilot/eval.json
   ```

4. **Short run first.** Done, see
   [PROGRESS.md](PROGRESS.md#20-the-ppo-check-run-2026-11-16): the win rate
   went from 0.61 to 0.87 in 20,000 decisions, and the held-out win rate
   from 0.56 to 0.73. Before the pilot, count faints per episode so the
   logs show the clean-win rate, and look at the two battles that got
   worse. It ran 20,000 decisions on the train split with 14 envs, in 49
   minutes. A second check run, with the type matchups, the faint penalty by
   strength, and faint counting, fixed both of those battles and took the
   held-out clean-win rate from random's 0.03 to 0.23 (§22). The command:

   ```bash
   ~/venvs/nuzlockerl/bin/python scripts/train_ppo.py --states <train states> \
       --total-decisions 20000 --run-dir runs/pilot_check
   ```

   Check that decisions/s stays near 7.8, the CPU stays below the thermal
   guard's limit, entropy doesn't collapse in the first updates, and no
   episode ends STUCK.

5. **The pilot run.** Done: 300,032 decisions in 14.1 hours (§24).

   ```bash
   ~/venvs/nuzlockerl/bin/python scripts/train_ppo.py --states <train states> \
       --total-decisions 300000 --run-dir runs/pilot
   ```

   Evaluate the checkpoints at about every 50,000 decisions on both splits
   with `eval_ppo.py`.

6. **Decide.** Done: keep training on the emulator, and make the battles
   more varied (§24, and [After the pilot](#after-the-pilot)).

## How the battle set was revised

The first set, with the wild Pokémon's own moves, couldn't run the pilot
(§18): random play won 87–100% of most battles, Shuckle's Wrap and Encore
ended 95% of its battles STUCK, and Cranidos's Roar ended all of its. The
generator now sets the enemy's moves and item (§19), so the enemies use
Roark's sets, and Shuckle is out until trapping is modeled. One open
question was why Bonsly faints on the first turn against the Starly lead
without hurting it: it's Selfdestruct, whose damage the env misses
(PROGRESS.md §23).

## What to watch

`scripts/plot_runs.py runs/pilot` draws the win and clean-win rates against
decisions trained, as `runs/progress.png`. For the random-play baseline
of step 2, pass `--baseline-win 0.56 --baseline-clean 0.06`, the train
split's (PROGRESS.md §24). The other charts, each with `--out`:

| Command | Shows | Look for |
|---|---|---|
| `--view health` | Entropy, KL, clip fraction, explained variance, value loss, decisions/s, CPU temperature, episodes to look at | The table below. Episodes to look at (STUCK, TURN_CAP, ENDED, or a result the game contradicts) should stay 0 |
| `--by-battle` | Each battle's clean-win rate (`--metric win`, `length`, `dry`) | Battles that stay light. With `--metric length`, a battle stuck at 1 decision: nothing the agent does matters there |
| `--view faints` | Per battle, faints per episode of the strongest Pokémon and of the rest | The strongest's line falling below the others': the fodder trade |
| `--view picks` | Per battle, decisions by kind: attacks by type matchup, status moves, switches, Struggle | Immune picks near 0; super-effective picks rising where the team has them |
| `--view moves` | Per battle, each move's share of the decisions | One move used everywhere, or Helping Hand, which fails in a single battle, not dying out |

`runs/<run>/metrics.jsonl` has one line per update:

| Field | Healthy |
|---|---|
| `win_rate`, and `states.<state>.win_rate` | Rising above the random baseline on every train state, not only the easy ones |
| `entropy` | Falls slowly. Near 0 early means the policy collapsed; raise `ent_coef` |
| `approx_kl`, `clip_frac` | Small and steady. Large jumps mean the learning rate is too high |
| `explained_variance` | Rises toward 1 as the value function learns |
| `decisions_per_s` | About 6 with 14 envs, since episodes wait for the game's result (PROGRESS.md §23). A drop means STUCK episodes or CPU throttling |
| `cpu_temp` | Below the guard's 99 °C |
| `result_mismatches` | 0. A WON or LOST that the game's own result contradicts |
| `states.<state>.picks`, `.moves` | Decisions by kind and by move |
| `states.<state>.mean_ace_faints`, `.mean_other_faints` | Faints per episode of the strongest Pokémon and of the rest |
| `states.<state>.pp_ran_dry` | Moves run out of PP, a baseline for the gauntlet, where PP carries over |

## How to decide

These are proposals. Set the final numbers once the baseline is known.

- **Count the decisions to a threshold.** For example, the decisions until
  the train split's win rate is 0.3 above random. This is the number that
  compares the emulator with a simulator.
- **Learns within budget, and held-out improves too:** keep training on the
  emulator. Move on to the real bosses (see below).
- **Learns train but not held-out:** it memorizes matchups. Try more
  varied battles before blaming the emulator.
- **Flat near random after 300,000 decisions:** first look for bugs in the
  observation, the mask, or the rewards. Only then plan a Python battle
  simulator for training, keeping the emulator for evaluation.

## Limits of this pilot

- **Wild battles only.** The enemies have Roark's moves and held items
  (§19), but each fights alone, as a wild Pokémon. His real team fights in a
  row: Bonsly 15
  (Stealth Rock, Selfdestruct), Lileep 13 (Giga Drain, Recover), Gible 14
  (Flamethrower, Earth Power), Corsola 14 (Recover, Light Screen), Shuckle
  13 (Toxic, Curse, Sand Tomb), and Cranidos 16 (Head Smash, Rock Polish),
  all with held items. Trainer battles need the walk to each trainer, or a
  way to start one from RAM (roadmap step 3).
- **Effects aren't in the observation.** Stealth Rock, Light Screen,
  Sand Tomb's trapping, and Curse need roadmap step 1's RAM first. The RAM
  is now found (PROGRESS §43), and the observation has them (§44).
- **No double battles.** 55 trainers in the hack fight doubles.

## After the pilot

The pilot learned its 10 training battles in about 30,000 decisions. The
held-out battles gained less, and one got worse with more training
(PROGRESS.md §24). The emulator stays.

**The goal:** beat Platinum Kaizo under the README's rules, with a model
that can then be placed in another Nuzlocke game and learn to beat that one
on its own, given time. Emerald Kaizo is the second game (step 7). So the
system is built to move (see [Built to move](#built-to-move-to-another-game)).

Decided on 2026-11-17 (PROGRESS.md §25): **the agent learns everything in
live runs**, from Twinleaf Town to Roark's badge under the README's rules.
Generated battles are no longer a training source; they stay only as a test
(step 6). The walk is scripted at first, which teaches nothing; it only gets
each run to the decisions. In order:

1. **The live game's battles in the env.** A run meets what a generated
   wild battle never shows, and each of these ends an episode today:
   - **Trainer battles.** Done (PROGRESS.md §26). The wait was a level-up's
     text, not the trainer's; Barry 1 now ends on the game's own result.
   - **Level-up prompts.** Done in battle (§26): B through the level-up text
     and stat boxes, and a stand-in choice for a fifth move (forget the
     lowest-valued move if the new one is worth more). Make it the agent's
     choice later. Evolution comes after the battle, so it belongs to the
     route runner (step 3).
   - **Trapping and Encore** in the action mask. Done (PROGRESS.md §27),
     checked action by action against what the game accepts.
   - **A wild Pokémon's Roar or Whirlwind** ends the battle, and the run
     goes on. Done (PROGRESS.md §29): the episode ends as FLED, read from
     the game's result, with 0 reward.
   - **The enemy's first move is fixed in a saved battle state.** Done for
     generated battles (PROGRESS.md §28): they are saved 10 frames before
     the enemy picks. The restart states of step 3 must be saved before a
     battle's command selection too, and checked to reload the same after
     another battle.
   - **The one early double battle** in the ROM (Interviewers Roxy & Oli,
     trainer 368, level 6) is vanilla's unused entry (PROGRESS.md §30).
   - **The Jubilife City multi battle** comes after Roark (PROGRESS.md
     §33): its trigger arms only once the Oreburgh Gym's script runs. The
     env needs it for the second gym, not the first: the target screen, and
     the second enemy and the partner in the snapshot.
2. **Catching and the Nuzlocke rules.**
   - **A Poké Ball action,** allowed only in a wild encounter the rules let
     it catch (a route's first new species, or a shiny), and only while the
     bag has a ball. Done in the battle env (PROGRESS.md §31): the caller
     passes `catch` at reset, which the bookkeeping below will decide. It taps through the bag by touch and handles the catch
     flow: the Pokédex entry, the nickname prompt, and the PC when the party
     is full. The catch result is already read (`battleResult` 4, roadmap
     step 4).
   - **Bookkeeping:** the first encounter per route, the duplicates clause
     from evolution lines, the shiny clause (`scenario.is_shiny` already
     tells a shiny from its PID), a fainted Pokémon out for good, and the
     level cap. Done (PROGRESS.md §32): `src/nuzlocke.py`. Its `encounter`
     answers the `catch` the battle env takes at reset.
3. **A scripted route runner to Roark.** Scripted inputs walk a fixed path
   from Twinleaf Town to the Oreburgh Gym, through the real encounters,
   trainers, text and story scenes, and heal at each Pokémon Center. An
   episode is a run, from the start to Roark's badge or a wipe. The agent
   learns, from scratch, every battle and every catch decision the run
   brings. In order:
   1. **Survey the way to Roark in this hack.** The story beats, the
      battles that can't be avoided, the trainers in the way, the Pokémon
      Centers, and where the player gets Poké Balls. Sources: the decomp's
      scripts for the vanilla order, the hack's trainers (`romdata.trainer`),
      and a playthrough with `src/drive.py` that saves a milestone state at
      each beat, after the existing 00 to 05. The hack may have moved things.
      Done (PROGRESS.md §33), in [ROUTE_TO_ROARK.md](ROUTE_TO_ROARK.md),
      with milestones 06 to 16, through Roark's badge.
   2. **Overworld primitives** (`src/overworld.py`), moved over from the
      playthrough's scratch driver (§33) and each checked on milestones 04
      to 16. In order:
      1. **Floor height first.** Done (PROGRESS.md §34). The player's tile
         is read as (x, z, height) (`gen4.read_player_tile`), and
         `overworld.explore` walks every tile of a map that way. The 18 maps
         of the route each have a walkable graph (`scripts/explore_maps.py`).
         Exploring from the ROM's height data was set aside: the emulator's
         answer is exact, and the method carries to Emerald wherever the
         player's height can be read.
      2. **Walking to a tile** on that graph, and retrying when a person
         blocks the way. Done (§34): `overworld.walk_to` plans again after
         every step and waits when blocked.
      3. **Advancing text** until the scene ends: B until `gen4.field_task`
         reads 0 (§33). B never starts a new talk. A yes/no that must be yes
         loops on B, so those take A: Rowan's Pokédex and the clowns'
         quizzes. Done (§35): `overworld.advance_text`.
      4. **Talking to a person** (stand next to them, face them, A), and
         **entering a door** (walk into it from the street, or on toward the
         wall from an exit mat). Done (§35): `talk_to`, `talk_from` (the
         nurse, across her counter), and `take_exit`, which finds the step
         to a map in the walkable graph.
      5. **Detecting a battle's start** (`gen4.in_battle`), **a trainer
         spotting the player** (a field task on a tile in a trainer's
         sight), and **a whiteout** (the player is sent home before any
         Pokémon Center, to the last one after, with the party healed).
         Done (§35): `spotted_by`, and `advance_text` returns "battle" when
         one starts and carries a lost battle through to the whiteout.
      6. **Rebuilding the milestones** 06 to 16 from input scripts made of
         these primitives, so another machine can make them. They keep the
         survey party: they're fixtures for these primitives, not run starts.
         Done (§36): `scripts/make_milestones.py`, with the map start states
         and the test fixtures.
   3. **Battles inside a run.** The battle env attaches to a battle already
      running in the runner's emulator, instead of loading a state. The
      attach is done (PROGRESS.md §37); the restart states come with training
      (sub-step 10):
      - When a battle starts, the runner saves its restart state at once,
        long before the enemy picks its first move. The state must pass
        §28's check that it reloads the same after another battle.
      - The runner hands the emulator to the battle env, which runs on to
        the first prompt as its reset does now. The playthrough instead
        saved a state at each battle and reset the env from it, which works
        but writes a state file per battle.
      - When the battle ends (WON, FLED, CAUGHT or LOST), the script goes
        on.
   4. **The route script:** done (§37), `src/route.py`. Segments from Twinleaf Town to the Oreburgh Gym,
      one per row of the order in [ROUTE_TO_ROARK.md](ROUTE_TO_ROARK.md),
      each a list of waypoints and story actions ending at a checkpoint (a
      map and a tile). The script is position-aware, so a wild or trainer
      battle anywhere in a segment only pauses it. It includes visits to
      the Pokémon Centers in Sandgem Town, Jubilife City and Oreburgh City.
      Since §39 it also trains up on Route 202 to level 11 and heals between
      trainers, since a lone level-7 starter can't pass Route 202. These are
      scripted like the walk, and step 5 makes them choices.
   5. **The rules in the run.** Done (§37), in `src/run_env.py`.
      - `nuzlocke.Run` gets the route's name from `gen4.read_location`, and
        the wild Pokémon's species and shininess (`scenario.is_shiny`).
        `encounter()` becomes the battle's `catch` option.
      - The run records catches, faints and bosses beaten.
      - Until the next Pokémon Center, a fainted Pokémon stays in the party
        but out of battle: no switch to its PID.
      - A wipe, or a whiteout, ends the run.
   6. **The party and the PC at each Pokémon Center.** Two kinds of change:
      - **Enforced by the rules:** every fainted Pokémon goes to the PC,
        where it stays for good. Done (§37; since §46 a rule of the PC
        choice). It isn't left to the agent, which would otherwise break the
        rule while it learned.
      - **Learned by the agent:** which living Pokémon to take along and
        which to leave in the PC. Done (§46): at each Pokémon Center the
        agent is asked about each living Pokémon in turn, the party's first,
        then up to six in the PC, take along or leave. The rules are masks:
        a party of 1 to 6, and before Roark no Pokémon over his cap while one
        at or under it can come. The observation shows the party, the PC's
        living Pokémon, the one asked about and the cap. The lead: done
        (§51). After those choices the agent picks which Pokémon of the new
        party leads, so a caught one can start battles and gain experience.
      - The moves are written in RAM (`scenario.pc_swap`) until the PC's
        deposit and withdraw screens and the overworld party menu are mapped,
        as the battle bag was. It is the first part of the roadmap's
        team-building policy (step 5).
   7. **After battles.** Move learning is handled in battle (§26). An
      evolution scene after a battle is let run: the Pokémon evolves. Done
      (§38): the text after a battle takes A. A fifth move offered on
      evolution then replaces the first move slot, a stand-in to become the
      agent's choice.
      Picking up items is left out for now (the roadmap's Items).
   8. **The episode.**
      - One episode is a run from the starter choice, to Roark's badge, a
        wipe, or a step budget.
      - **The starter is the agent's first decision** (done, §37): one of the three in
        Rowan's briefcase, each shown with the same features as in battle
        (types, stats and moves, from the ROM). The milestone state
        `01_starter_turtwig_box_screen` is at that screen; the choice and its
        confirmation get mapped like the other screens. Its payoff shows
        only over the whole run, so it is learned slowly, as a choice among
        three over many runs.
      - The rewards are the battle rewards of now, plus **+20 for each boss
        beaten**, to start with:
        - Beating Roark is already worth about +11 in battle rewards (his 6
          faints and the win). The badge should be the run's biggest single
          reward, above any ordinary battle's +6 to +10.
        - +20 is about the cost of three strong faints (−8, −7, −6). The
          agent will spend fodder (−2.4 each) for a badge, but not trade its
          best team for one, and it needs that team at the next gym.
        - The swing at Roark is then about +31 for a win against about −30
          for a wipe.
      - **The discount must rise with the episode.** At PPO's γ = 0.99, a
        reward 250 decisions away keeps 8% of its value, so the badge would
        barely reach the starter choice. Runs use γ = 0.999 (78% over 250
        decisions). The timing run (sub-step 9) shows how long a run really
        is; tune both then.
      - The decisions are the starter, the battle actions, the ball where
        the rules allow it, and the party and PC choices at each Pokémon
        Center.
   9. **Time one run first.** Before building training on it, play a few
      runs with random battle actions. Measure the frames, the battles and
      the decisions per run, and the runs per hour on 14 envs, to know what
      training will cost. Done (§38): `scripts/time_runs.py`.
   10. **Train.** Built (§38): `train_ppo.py --runs`. PPO over runs, with restart states. Every battle of every
      run leaves a restart state; start some episodes from them, so that
      later battles, Roark's above all, get practice while most early runs
      still die on the first routes. As the policy gets through the early
      routes reliably, more runs reach Roark on their own, so lower the
      share of restarted episodes with it. Some restarts stay useful even
      then: survival multiplies over the 25 or so battles before Roark, so
      98% per battle still brings only about 60% of runs to him. This is
      for training only: a run that counts plays from the start, with no
      restarts.
   11. **Get catching learned, then Roark** (the review in §53; papers in
      [REFERENCES.md](REFERENCES.md)). None of this changes the game, and
      only the reset in c touches what was learned.
      - **a. Catchable battles in the restart mix.** Mark each restart
        state with whether its battle allows a catch, and start a share of
        restart episodes from those. The restarts already "return, then
        explore" (Go-Explore); this picks where to return to. Later, weight
        each state by how much is left to learn there (Prioritized Level
        Replay). Built (§54): `--catch-restart-share`.
      - **b. The run in the battle observation.** Append whether a catch
        is allowed, the route progress and the level cap, which the critic
        can't see in battle now. Widen the checkpoint for them, as Dota's
        "surgery" did. Fix the comment at `src/ppo.py:252`: returns now
        reach about 130, not 13. Built (§54).
      - **The switch point.** runs9 tests the catch reward of 50 alone. If
        its throw odds at a chance stay under 1% at about update 950
        (2026-11-26, midday), widen runs9's newest checkpoint for b, and
        train on with a and c: `widen_checkpoint.py --reset-ball`, then
        `--catch-restart-share 0.5`. The user stopped runs9 at update 937,
        with its throw odds at 0.19%, to re-evaluate before the switch
        (§56). §55's metrics show what the next run does with its chances.
        runs10 started that day, after a second review (§57).
      - **c. Reset the ball's output row** at the switch, the user's call.
        It still holds what it learned when a catch paid 0 (bias −0.32,
        the largest weights of any action). Primacy Bias resets the last
        layers on a schedule and leans on a replay buffer to recover; PPO
        has none, so only this row is reset, once. The user agreed. Built
        (§54): the throw odds at catchable battles go from about 0.1% to 14%.
      - **d. A steadier critic.** It explains about two thirds of the
        return's variance. PopArt normalizes the value targets and keeps
        the critic's outputs as they are, so it suits a resumed checkpoint.
        Check `ppo.Config` against Andrychowicz et al. as well, for example
        the critic's 64 hidden units for 1,813 inputs. Do this if b doesn't
        lift the explained variance.
      - **e. A backward curriculum toward Roark,** once runs bring caught
        teams to him. No run has fought him, so the agent has never seen
        the boss reward. Salimans and Chen start episodes near the goal and
        move the start back as the agent succeeds; Florensa et al. keep the
        starts it wins from only sometimes. Here the starts would be the
        agent's own late restart states with a caught team under the cap.
      - **f. Experience for caught Pokémon,** the blocker for the badge.
        The lead choice (§51) is the first lever. If caught Pokémon still
        stay far under the cap, let the agent choose who fights the
        scripted grind on Route 202 (`route.py`). Since §60 the grind goes
        on until every party Pokémon has its level, and a second grind in
        Oreburgh Mine raises the team to Roark's cap after the gym's
        trainers.
      - **g. Does a catch help the rest of the run?** The second review's
        test (§57): from each catchable battle, play the run to its end
        with and without the catch, and compare the return after it. If a
        catch adds nothing, the agent is right not to catch, apart from
        the catch reward. Done (§58): under runs9's policy a catch costs
        the rest of the run about 43.
      - **h. An existence proof.** One run that takes Roark's badge under
        the rules with the agent's actions. Its states then become
        restarts along a winning path (Salimans and Chen). First, the
        user's call on items in battle: Roark's six Pokémon all hold one,
        and the agent has no item action. A scripted player (§59,
        `scripts/scripted_run.py`) got no further than step 46 of 71 in
        17 runs, and found three route bugs on the way. Items in battle
        stay banned (§60). With the team grinds, 15 more runs got no
        further than step 38 of 80. Since §61 the agent and the scripted
        player can run from wild battles, use Rare Candies and give held
        items, and the scripted rules handle Bide and feed a weak catch.
        In 17 more scripted runs (§62), none got past step 40, Barry's
        second team. The user chose to train anyway (§63). No run,
        scripted or trained, has yet shown that a team can reach the badge.
      - **i. The cap when it's broken.** End a run once no living Pokémon,
        in the party or the PC, is at or under the cap. §60 put this after
        item h. runs12 (§63) shows it can't wait. Given Run, candies, held
        items and the team grinds, the agent used them all on a lone
        starter. In 1,007 runs it caught 61 Pokémon, and none was alive at
        its run's end. About 40% of runs reached Roark's tile with only a
        starter over the cap, and ended there with no fight. A third
        review (2026-11-28) says to make the change now. Restart states
        whose living Pokémon are all over the cap are dropped when picked,
        or many episodes would start already over. Built (§64).
      - **j. A team score** (potential-based shaping; Ng, Harada and
        Russell 1999). Each decision also pays γΦ(s′) − Φ(s). Φ is K times
        the sum of level ÷ cap over the living Pokémon, in the party or
        the PC, at or under the cap, and 0 once the run ends. A catch pays
        a little, training it toward the cap pays as it grows, and its
        death, or a step over the cap, takes back all it earned. Shaping of
        this form leaves the best policy as it was, so it can't be farmed.
        The catch reward can: it pays at the catch whether or not the
        Pokémon is ever of use. K is 50, so a Pokémon trained to the cap
        is worth what a catch is. `CATCH_REWARD` stays at 50, since it is
        what gets throws tried at all (§50 to §56). Built (§64).
      - **k. No Rare Candy past the cap.** Mask a candy that would take a
        Pokémon over the cap. It is a rule as a mask, like the others, with
        no reward. This project ends at Roark, and a candy past 16 is no
        use against him. Built (§64).
      - **l. Log who gets each candy, and who fights Roark.** A candy's
        pick names the starter or a catch. Each boss battle records the
        party: species, level, and caught or starter. runs12's 8 Roark
        fights can't be told apart now. Built (§64).
      - **m. The catch odds in the observation.** The agent sees the wild
        Pokémon's HP and status, but nothing tells it they set the odds.
        It throws at about 4% of its chances, too few to learn that from.
        Append the odds of the next throw: the Gen 4 formula, from the
        species' catch rate in the ROM, the ball, the HP and the status. A
        player sees the same HP bar and status, and knows the rule. It adds
        no reward. The checkpoint is widened for it. Built (§64).
      - **runs13** builds i to m and trains from runs12's newest
        checkpoint, widened for m. Started 2026-11-28 (§64).
        - Return will fall, since lone-starter runs now end near step 40,
          not 79. Don't judge by return.
        - Judge by two numbers: caught Pokémon alive at a run's end, above
          0, and Roark fights from parties of more than one.
        - Stop rule: if both stay flat for about 50 updates (about 9
          hours), the wall is Barry's second team. The next work is then
          the route before him, not training.
      - **runs14** (§65), after a fourth review. The first of runs13's two
        numbers can't move: a run now ends at the cap or in a wipe, and
        neither leaves a caught Pokémon alive, but one in the PC or over the
        cap. The catch reward could still be farmed, since a catch's death
        took back only its level's share of the team score. The user's
        calls: the catch reward is paid through the team score, and a
        Pokémon over the cap goes to the PC before the mine grind. runs14
        trains from runs13's newest checkpoint.
        - Judge by `mean_team`, the living Pokémon at or under the cap,
          a run's mean over its events. A lone starter reads about 1. Then by
          the mean route step, which fell to 29 at the cap end, the highest
          caught level, the share of candies that go to catches
          (`candy_caught`), and Roark fights from parties of more than one.
        - Watch Run: a death now costs far more than a wild win pays, and a
          team that flees every wild battle stays under-levelled.
        - Stop rule: if `mean_team` and the mean route step stay flat for
          about 50 updates, the wall is Barry's second team, and the next
          work is the route before him.
        - Change one thing at a time from here, so a run can say which
          change helped.
        - Catching (§66): watch the share of catchable battles that end in
          a catch, not the knockout share. If it stays under about 20% for
          50 more updates (to about update 1350), act, one change at a time.
          First, on the first turn of a battle where a catch is allowed and
          a ball is left, mask the attacks, so the agent throws or runs. It
          takes a choice away from the learner, so it is the user's call.
          Second, a small imitation loss on the scripted player's throws.
        - Stopped at update 1360 by the stop rule (§67): about one catch
          a run, Roark always by a lone Geodude, and no fresh run past
          step 72. The watch line of 20% was too low to catch it.
      - **runs15** (§67): on the first turn of a battle where a ball may be
        thrown, only the ball and Run. Trains from runs14's newest
        checkpoint, with the same flags. The end logs show where runs die
        (`end_steps`, `end_battles`) and the balls left.
        - Pass marks, set before it starts: catches per fresh run at 1.5 or
          more, a fresh run past step 72, and a Roark fight by a party of
          more than one.
        - If the first holds and the others don't after about 50 updates,
          the wall is survival, and the end logs show where. If catches
          stay under 1.5, hold the rule for more than one turn.
        - Stopped at update 1410 by the stop rule (§68): no pass mark
          met. Catches peaked at 1.52 a fresh run and fell as the fled
          share rose from 22% to 44%. A longer rule isn't the next step:
          the critic check shows the team score pays catches back.
      - **The existence proof** (§68): checkpoint 1410, throwing at every
        chance, played 933 runs from late two-catch states and fresh
        starts. None reached Roark; teams die between steps 57 and 66,
        most at the gym's trainers Jonathon and Darius, before the mine
        grind. Next is the user's call:
        the route's order, a reward that isn't paid back, or the scripted
        player from the late two-catch states.
      - **The grind first** (§69, on a test branch): a grind to 13 by the
        mine's door, before the gym's trainers, with the starter kept, and
        a test player that switch-trains catches. The grind now holds (73
        of 83), but teams die at Mason and Colin (step 58) and at the gym.
        Darius's team killed the starter in every gym win. 2 runs reached
        Roark, each as a lone catch, and lost. The scripted player's moves
        did no better. No team of more than one reached Roark.
      - **Where the experience goes** (§70, a review's tests, no
        training): the grind first is in main. Test 1 trained each catch
        to 14 before Mason and Colin. The catches came out at 14, but
        about 6 in 10 runs still died at step 58, and none got past
        Darius. Test 2 also benched the starter at every Center after the
        grind: no run got past Mason and Colin (0 of 41; §73), so main
        keeps the starter. Neither met the pass mark: more than one
        Pokémon alive at Roark's door, at 14 to 16.
      - **A Sticky Barb decides Darius** (§72). Jonathon's Onix holds one,
        and the Monferno's contact moves take it. With the barb, 0 of 37
        beat Darius. Taken off at the Center, through the party menu, 22
        of 38 paired replays won. The route now takes it off after each
        nurse (the user's yes). The Monferno still died in every Darius
        win. The starter check is dropped: no writes to the game.
      - **runs16: training on the fights** (§73, running). From
        checkpoint 1410, with saved starts at Mason and Colin and at
        Jonathon added to restarts/, and nothing else changed. With its
        own lead, the starter, the policy beats Mason and Colin 40 of 40
        and Jonathon 37 of 40. The wall is the grind after the gym (step
        73): 130 of 212 runs end there, as the catches arrive at about
        level 4 and grind alone.
      - **runs17: the starter through the grind after the gym** (§74,
        the user's call). Only the last Center before Roark leaves it in
        the PC. From runs16's checkpoint 1500. Almost no run ends at step
        73 now, and most reach Roark, but each loses there with a lone
        catch at about level 4 (§75): the starter takes the grind's
        experience, and the policy never leads with a catch or switches.
      - **runs18: exploring switch training** (§75, the user's call).
        Scripted, a catch that leads and switches to the starter goes
        from 4 to 13 in the grind. runs18 added extra entropy bonuses at
        lead choices and at a battle's first turn with a switch, from
        runs17's checkpoint 1630. They changed nothing in 50 updates
        (§76): 5 lead changes in 4,551, catches still at about 4.
      - **runs19: a reward at Roark's door** (§76, stopped at update 1723
        with no change, §77; the user's plan). `DOOR_REWARD` pays 100 per party Pokémon at the cap, by
        level, as Roark's battle starts, and isn't paid back like the
        team score. From runs18's checkpoint 1680, without the extra
        bonuses. Scripted switch training in both grinds brings a catch
        to 16, but a lone catch at 16 lost to Roark 5 of 5: Bonsly, a
        Rock type, beat a Zigzagoon at 16 in two turns. Pass marks at
        update 1730: a catch at 14 to 16 at Roark in most runs, then more
        than one Pokémon there.
      - **A scripted manager, tested with no training** (§77, the
        reviewer's plan in `docs/REVIEW_PLAN.md`). A script makes the
        catch, PC, lead and candy choices, and the policy plays every
        battle, in fresh runs to Roark. After ten versions, no team
        knocked out more than 1 of Roark's six, and 5 catches did no
        better than 3. The gym's trainers need the starter at 29 or 30,
        which takes the first two grinds, and the last grind's 60 battles
        bring the catches to 12 to 14.
      - **Next: the user's call on step 5** of the plan: a route for
        better catches, a longer last grind or "keep grinding or move on"
        as an agent decision, or teacher runs anyway. Teacher runs were
        planned after runs19's read; the plan now holds them until a
        managed team comes close.
      - **Later: one encoder for all party slots** (Deep Sets). The switch
        outputs to party slots 4 to 6 have never been trained; a shared
        encoder trains them from every slot, and suits step 7. It changes
        the network, so it fits a fresh run.
      - **Not planned now:** a novelty reward (Random Network
        Distillation), since the gap is one action at known states and it
        adds a reward; and RUDDER, since the catch reward already pays at
        the catch. The masks stay as they are, as Huang and Ontañón back.
        Nor a reward at checkpoints before Roark by team size, the user's
        question (§64): the team score in j already pays for a team at
        every point. A one-off checkpoint reward stays paid when the team
        dies after it, and it pays for how many, not how strong. If the
        agent still keeps no team after runs13, the lever is e, starts near
        Roark with a caught team, not another reward.
        Nor a penalty for running from a battle where a catch is allowed,
        the user's question (§66). Running already loses the area's catch,
        worth about 66 in the team score, so a penalty would charge twice.
        Most of those battles end in a knockout, not a run, and a penalty
        would push the agent to stay and fight. Running is allowed by the
        rules, and sometimes it is the right play. Nor the number of balls
        left in the observation: a run has 30 and can catch at most 5.
4. **Roark's real fight.** Effects in the observation (roadmap step 1):
   Stealth Rock, Light Screen, Sand Tomb's trapping, and Curse. Runs reach
   Roark without them, but the agent then fights him blind to those effects.
5. **Learned walking.** Replace the scripted walk with learned movement.
   Reward each waypoint of the runner's path once per run, the first time
   it's reached, so the walk can't be farmed and doesn't need a novelty
   reward. Then let it choose the parts of the walk that are real choices:
   optional trainers, training up to the level cap, items and detours (the
   roadmap's Items, step 5).
6. **Measure.**
   - **Counted runs,** from the start with no restarts: how far each run
     gets, badges, and Pokémon lost.
   - **A generalization test.** Every run meets the same trainers, so
     nothing in the runs tells learning from memorizing them (§24). Battles
     generated against Pokémon the runs never meet test that, used only to
     evaluate, never to train.
   - **The simulator question.** Count the decisions a run takes and the
     runs it takes to reach Roark reliably. If that is weeks of emulator
     time, plan a Python battle simulator for training.
7. **Emerald Kaizo, the transfer test.** Once the Platinum loop works, put
   the model in a second game and measure the goal directly.
   - **A second stack:** a GBA emulator from Python (mGBA; PyBoy runs only
     Game Boy games), a Gen 3 adapter for the RAM layout and decryption,
     and button menus instead of touch. Gen 3 mechanics differ: a move is
     physical or special by its type, not by the move.
   - **The test:** train the Platinum model and a fresh one on Emerald Kaizo
     with the same budget. How much faster the Platinum model learns is the
     transfer. KP Labs' agent won 12 trainer battles there; that's the
     baseline to beat.
   - GBA hardware is far simpler to emulate than the DS, so Emerald runs
     should cost less. Not measured here yet.

### Built to move to another game

Everything specific to Platinum is something a human must redo for the next
game, so keep it in one place and keep it small:
- **Skills in the weights, facts from the ROM.** The policy learns what
  every Pokémon game shares: type matchups, when to switch, protecting the
  ace, spending fodder, PP and HP. What differs between games is read from
  the game's data while it plays and put in the observation: which Pokémon
  live on which route, the next boss's team, the obstacles ahead and the
  field move that clears each. In a new game the same model reads that
  game's facts, the way a player uses a guide, instead of discovering each
  one by losing runs.
- **One game adapter:** memory reads, inputs, ROM data, and the route ID
  behind one interface. The env and the policy use only that interface.
- **The rules as a config file,** read by the action mask and the rewards,
  so each game can come with its own rules.
- **Rewards from events every game has:** a faint, a win, a badge, a catch.
- **A game-neutral observation.** It already uses no species or move IDs.
  Add each move's effect, so a move it has never seen still makes sense.
- **Scripted pieces are scaffolding.** The walk (step 5), the level-up
  answers (step 1) and the text handling (step 3) each get replaced by a
  learned or generic version, since a new game would need them written
  again.
- **Memorizing doesn't transfer.** Knowledge of Platinum Kaizo's trainers
  is useless in Emerald. General battle skill is what shortens learning
  there, so the generalization test of step 6 matters here too.
- **Randomized ROMs are a later tool for robustness:** a randomizer such as
  the Universal Pokémon Randomizer, which supports Platinum, gives
  different trainers and wild Pokémon on the same maps. Not needed now.

What this order costs: no training runs until steps 1 to 3 work, and the
first runs learn slowly, since a run meets each trainer once and early
deaths spend most of the practice on the first routes. The restart states
soften that.

The walk is scripted before it's learned because the way to Oreburgh is close
to linear. Learning it costs a lot of steps and doesn't make the run better.
The choices that matter on the way are the battles and the catches. A
scripted walk gets every run to them quickly.
