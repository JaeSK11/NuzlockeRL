# Review plan: getting a real team to Roark (2026-12-05)

Written by the outside reviewer session for the main coding agent. It
collects the review's findings since runs17 and the changes it proposes,
in the order it would do them.

The user decides anything marked **User's call**. Nothing here is
approved until the user says so.

## Standing rules (unchanged)

- No writes to the game or the map. Button inputs and RAM reads only.
- Reward changes, rule changes and masks are the user's call.
- One change at a time. Set pass marks before a run starts.
- Tests that run beside training are pinned: `taskset -c 15 nice -n 10`.
- Record each issue, cause and fix in `docs/PROGRESS.md`.

## The diagnosis

Battles are learned well. Team management is not learned at all, and
more rewards will not fix it.

Measured, from `runs/runs17` to `runs/runs19` (693 runs):

| Choice | What the policy does |
|---|---|
| Catchable battles (2,150) | flees 79%, catches 19% |
| Catches per run | about 0.6, almost always a level-4 Zigzagoon |
| Balls left at a run's end | 27 |
| Rare Candies | 3,853 to the starter, 73 to a catch |
| Lead | kept 21,555 times, changed 20 |
| Roark's party (576 logged fights) | a lone Zigzagoon or Burmy, level 4 to 6 |
| Speed | 1.5 decisions a second, about 150 runs per 50 updates |

Three causes (inferred from the above and from §68, §75, §76):

1. **Every management choice has collapsed to one option.** PPO learns
   only from what it tries. It never throws late, never leads a catch
   and never feeds one a candy, so no reward for those choices is ever
   seen. This is why the entropy bonuses (runs18) and the door reward
   (runs19) changed nothing.
2. **The behaviours only pay together.** A catch pays only if it is
   levelled. A levelled catch pays only with partners and the right
   type: a Zigzagoon at 16 lost to Bonsly 5 times in 5 (§76). Pushing
   one behaviour per run rewards none of them.
3. **Nothing yet shows the badge can be won.** Every test so far
   carried one or two catches, of types that can't hurt Rock.

## Step 0: checks before building (read-only)

- [x] **Name the encounter tables.** (Done, §77: 143 and 144 are Route 204, and 53 is the
      Ravaged Path, both off the route; 54 alone is the Gate.) The reviewer read the ROM's grass
      tables with wild levels of 12 or less (`romdata.encounters(i)`).
      The area names below are inferred from species and levels, not
      from map headers. Confirm each with `encounter_id_for_map`.

      | Table id | Likely area | Notable species (level) |
      |---|---|---|
      | 140 | Route 201 | Zigzagoon, Shinx, Starly, Bidoof, Mankey (4) |
      | 141 | Route 202 | Burmy, Sandshrew, Azurill, Shinx (5) |
      | 142 | Route 203 | Mankey, Natu, Shinx, Slakoth (8) |
      | 143 | Route 204? | all Grass: Shroomish, Budew, Lotad, Bulbasaur, Chikorita (9) |
      | 53, 54 | Oreburgh Gate | Machop, Makuhita, Mankey, Psyduck, Phanpy, Sandshrew, Aron, Cubone (5 to 8) |
      | 5, 6 | Oreburgh Mine | Machop, Aron, Sandshrew, Phanpy, Geodude, Onix (10) |

- [x] **List the real Rock counters.** (Done, §77: Machop and Bibarel win 5 of 6.) For each species above, list the
      damaging moves it knows at 14 to 16 and their effectiveness
      against each of Roark's six Pokémon. The reviewer's own check was
      crude (any move of a type that beats Rock).
- [x] **Does the route walk past table 143's area?** (No, §77.) If not, note what
      a detour would cost in steps and trainers.
- [x] **What health sends the grind on a heal trip?** (Any damage, §77.) Most catch deaths
      are in the mine grind. Players heal at half health, not in the
      red.
- [x] **Can the agent see that a wild foe knows Selfdestruct or
      Explosion?** (No, §77.) The mine grind is full of Geodude.
- [x] **Profile the 1.5 decisions a second.** (§77: about 60% is the route
      script between decisions.) If scripted walking
      dominates, more restart states near decisions raise the sample
      rate.

## Step 1: a scripted manager, tested with no training

This is the existence proof. It changes no reward, mask or observation,
and it trains nothing.

Build on the §75 and §76 scratchpad script. The manager makes the
management choices, and the policy plays every battle:

- **Catch:** throw at every catchable battle while a ball is left.
  Variant B: throw only when the species is on the counter list from
  step 0, and flee the others to save the encounter where the dupes
  clause allows.
- **PC:** take every Pokémon, up to the team size.
- **Team size:** a setting. Start at 3 (the starter plus two catches).
- **Grinds:** the lowest-level chosen catch leads and switches to the
  starter on the first turn of a wild battle (§75).
- **Trainers:** the starter leads (§76 showed that leading a catch into
  Mason and Colin loses the starter).
- **Candies:** to the lowest-level chosen catch, never to the starter.
- **Focus:** put experience and candies into the two best counters.
  Leave other catches in the PC as backups.

Run it from fresh starts through Roark, with paired seeds against the
policy alone.

Pass marks, set now:

1. Most runs reach Roark's door with two or more Pokémon at 14 to 16.
2. At least one run beats Roark.

What to log: the team at the door (species, levels), deaths by step and
foe, grind battles used, and how far each Roark fight got (his Pokémon
knocked out).

Reading the result:

- **A win, or close** (four or more of Roark's six knocked out): go to
  step 2.
- **Nowhere close with 3:** raise the team size to 4 or 5 and rerun.
- **Still nowhere:** the route is the limit. Go to step 5.

(Result, §77: neither pass mark was met. At most 1 of Roark's six was
knocked out, and 5 catches did no better than 3. By this reading, step 5.)

## Step 2: teach the policy from the manager's runs

Only after step 1 shows a team can win or come close.

- **Teacher runs.** In a quarter to a half of runs, the manager makes
  all of its choices (not only the lead and the first-turn switch, as
  first planned). The policy trains on those runs like any other.
- **An imitation loss on the manager's choices.** Add a cross-entropy
  term on the decisions the manager made, with its own coefficient.
  Reason: the policy holds these choices at about 0.1%. PPO's clipped
  update can raise such a choice only by about a fifth per update, and
  only while the advantage stays positive. A direct loss moves it in a
  few updates, and the reward then decides whether it stays.
- **Lower the teacher share over time**, to zero once the policy makes
  the choices alone.

The door reward (§76) stays as it is. It is what makes a levelled team
keep its value after the teacher share falls.

Pass marks: in the policy's own runs (not teacher runs), a catch at 14
to 16 at Roark in most runs, then more than one Pokémon there.

## Step 3: train backward from Roark

- Save the manager's states at Roark's door, with real teams, into the
  restart states.
- Train the Roark fight from them until it is won at a steady rate.
- Then add starts at earlier steps (the grind, the gym, Mason and
  Colin), so the badge's value flows back to the choices before it.

This is what lets the critic learn that a Machop is worth more than a
Zigzagoon: it wins with one and loses with the other.

## Step 4: let the agent see what a player would look up

Each is an observation change, so the checkpoint needs widening
(`scripts/widen_checkpoint.py`). One at a time, in this order:

1. **The next boss's types and level cap.** Without it the agent can't
   know Roark is Rock until it meets him.
2. **Whether the wild foe knows Selfdestruct or Explosion**, if step 0
   finds it can't see this already.
3. **Whether a critical hit from the foe's strongest move would knock
   out the active Pokémon.** This is the most repeated tip in the
   player threads the user collected. It is real work (a damage
   estimate), so it comes last.

## Step 5: only if step 1 fails

- **Route for better catches.** Visit the areas whose tables hold Rock
  counters, and order the walk so the dupes clause helps. A walking
  change, not a game change.
- **Keep the starter at the cap. User's call.** The starter reaches
  level 33 by the last grind, twice the cap, so the best Rock counter
  on the team never fights Roark. A rule that stops leading with a
  Pokémon once it reaches the cap would change that. §73 showed the
  middle trainers were not beaten without the starter, so test this by
  paired replays first.

## Later ideas

- **Branch and compare.** At a catch, lead or candy choice, save the
  state, play each option out a few times with the same policy up to
  Roark's door, and train toward the better one. The agent then finds
  the better choice by experiment. The reviewer's estimate is about 20
  minutes on 14 cores per choice tested, so about 70 a day.
- **"Keep grinding or move on" as an agent decision.** The agent then
  weighs the death risk of more grinding against a stronger team, and
  can grow toward a team of six if it pays. It doesn't tire, so the
  limits are deaths in the grind and the run's length.
- **An earlier heal in the grind**, if step 0 finds the heal trip comes
  late.

## What to stop doing

- **New rewards or bonuses for single behaviours.** Three reward
  changes and two bonuses failed for cause 1 above. Player tips go in
  as observations, route choices or teacher examples, not as rewards
  for following them.
- **Using 50-update training runs to test an idea.** Paired replays
  found every real cause so far (the Sticky Barb, the grind order, the
  team score's payback), and they take hours.
- **A longer throw-or-run mask, or a bigger catch value.** §68 showed
  both are dodged or paid back.

## The user's calls in this plan

| Call | Where |
|---|---|
| Run the scripted manager test | Step 1 |
| Teacher runs with an imitation loss, and the teacher share | Step 2 |
| Each observation addition | Step 4 |
| Route detours for catches | Step 5 |
| A rule that keeps the starter at the cap | Step 5 |
| Team size target: start at 3, widen if needed | Step 1 |
