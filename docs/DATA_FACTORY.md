# The data factory

One way to add, run, check and approve an NBA data source. Models read only what it publishes.

```mermaid
flowchart LR
  P{{"policy.json<br/>allowed?"}} -->|yes| F["Fetch<br/>raw bytes + receipt"]
  P -->|no| X["Stop: exit 3"]
  F --> S["Parse<br/>typed rows"]
  S --> C{"Contract<br/>types, ranges, ids, duplicates"}
  C -->|bad rows| R[("rejected rows<br/>with reasons")]
  C --> K{"Checks against<br/>something independent"}
  K -->|any fails| Q["Publish nothing, keep<br/>the last good data: exit 1"]
  K -->|all pass| L[("clean/<br/>rows + manifest")]
  L --> M["Compile<br/>one line per player and team"]
```

## Commands

```bash
python pipeline/data_factory.py board        # every source and where it stands
python pipeline/data_factory.py run          # every pilot batch, parents first
python pipeline/data_factory.py run --season current   # this season only, for a nightly job; the new season takes over on 1 November
python pipeline/data_factory.py run --season 2015-16   # backfill one older season (approved sources only)
python pipeline/data_factory.py run nba_box_scores 2025-26
python pipeline/data_factory.py verify       # re-hash everything, name what is out of date
python pipeline/data_factory.py compile      # coverage per player and team
python pipeline/data_factory.py new my_source
```

Data goes to `pipeline/data/lake`, which git ignores, or to `--lake DIR` / `HOOPS_LAKE`. `run --offline` rebuilds from files already on disk.

| Exit | Means | What to do |
|---|---|---|
| 0 | Everything published | Nothing |
| 1 | A check failed; the last good data stays | Read which check. Never loosen it to get past |
| 2 | A download failed | Try again later. If it repeats, the publisher moved or stopped |
| 3 | `policy.json` does not allow it | The owner decides |
| 4 | A program error, or a busy or damaged lake | Read the message; run `verify` |
| 5 | The command was not understood | Fix the command |

A run with several faults gives the first of 4, 1, 2, 3.

## What is on disk

- `raw/<source>/<batch>/`: the bytes as downloaded, each with a receipt (address, time, hash).
- `clean/<source>/<batch>.json`: the manifest. It lists the tables, their hashes, inputs, parents and checks. Writing it is the one step that publishes a batch, so a reader sees all of the old batch or all of the new one.
- `clean/<source>/<batch>/<table>-<hash>.jsonl`: the rows.
- `failed/`: the rows a failed run rejected.

## What each table is

`datafactory/contracts.py` is the definition; this is the map.

| Type | Table | One row is | Source |
|---|---|---|---|
| Tabular | `games`, `unplayed_games`, `team_seasons` | a game with its result; one still without; a team in a season | `nba_schedule` |
| Tabular | `roster_spots` | a player on a team's end-of-season roster | `nba_rosters` |
| Tabular | `player_games`, `team_games` | a box-score line | `nba_box_scores` |
| Tabular | `player_season_totals`, `team_season_totals` | a season, regular or playoffs, added up from the box scores | `season_totals` |
| Line-ups | `stints` | an unbroken spell on court | `nba_rotations` |
| Line-ups | `pair_games` | two teammates in a game: both on, one on, neither | `nba_rotations`, worked out here |
| Line-ups | `on_off_games` | the team with a player on and off court | `nba_on_off` |
| Movement | `shots` | a shot: where, by whom, with which ten on court | `nba_shots` |
| Movement | `player_season_metrics` | one tracking average (distance, speed, touches) | `hoops_tracking` |
| Text | `documents` | a Wikipedia article as it read on 30 September before the season | `wikipedia_bios`, `wikipedia_teams` |
| Images | `images` | a freely licensed photo's address, author and licence | `commons_images` |
| Identity | `entity_links` | an outside id for an NBA player id | `wikidata_players` |

## Rules

1. **Players are joined by NBA id, never by name.** Wikidata stores the NBA id, which links the text and the photos.
2. **Every row says when it became known** (`known_at`). Training code reads through `Lake.known_before(table, cutoff)`, which leaves out the cutoff day itself. Season averages carry the season's last day, so they cannot describe the season they come from. `entity_links` is dated by its lookup: use it to join, never as a feature. Which players have a biography at all reflects who later mattered, so use its words, never its presence.
3. **A missing value stays missing.** Nothing is filled with zero or estimated.
4. **A failed batch changes nothing.** The last good files stay, and whatever is built on it waits.
5. **The client says what it is.** It never poses as a browser, and a refusal is final. Its user-agent carries `HOOPS_CONTACT` when set, and the project URL (https://hoops.dumbmodel.com) otherwise; Wikimedia asks scripts for a contact. A personal address belongs in that environment variable only, never committed. The factory venv also pins `pyarrow==27.0.0` (`pipeline/requirements-factory.txt`, factory lane only — not the site, not CI) for the planned injury-report Parquet.
6. **Only the owner moves a source to `approved`** in `datafactory/policy.json`, with `decided_by` and `decided_on`. A pilot may fetch only the batches listed there. An approved source may also backfill any season it covers (`run --season <season>`, never before its first season); the listed batches remain the nightly/default set.
7. **Nothing here is cleared for publishing.** NBA statistics are for news or private, non-commercial use under the NBA's terms.
8. **Research and educational use only** (Cameron, 2027-01-01). That records the intended use; it does not lift any source's terms. Basketball-Reference stays blocked because its terms bar AI training, and nothing here clears fantasy or gambling use.

## Known gaps

- `roster_spots` 2025-26 has no Lakers or Hornets; the published file lacks them. It lists only end-of-season rosters.
- 65 preseason games of 2025-26 have no box score, and nine games have no rotations.
- During a season the publisher updates each file on its own day. Games of the last 7 days may be missing. An older one that is missing is named in the check and fails it, except in `nba_rotations`: that feed skips about one game in a hundred, so up to 2% (or three games) are named and let through. Rows of a game whose result the schedule has lost are rejected and counted; over 1% fails the batch, and once the season is over a single one does.
- In a running season `season_totals` holds the games whose box score has come. The manifest counts those still missing, and `known_at` is the newest game played.
- `roster_spots` of a running season is the roster on the day of the download, so it changes until the season ends.
- `entity_links` is looked up weekly, and `known_at` is the latest look-up, not the first.
- Wikipedia text loses the words of templates we do not know. Most are footnotes and editors' marks, but a few sentences lose a figure or a year, such as a sum adjusted for inflation.
- Nothing checks a season after 2025-26 against the league's own totals; only the sums inside our data are checked.
- Tracking averages have no allowed source after 2025-26.
- 197 of 2,626 team-games of 2025-26 have no pair margins: players were swapped between free throws while the clock stood still, so the order cannot be recovered, or the result differs from the box score. Their times are exact.
- There is one photo for each of 509 of 582 players, not one per season. `restrictions` marks files where the person's own rights apply.
- Wikipedia did not exist before 2001, so early seasons have no text.
- Text covers 30 teams and 37 players. There is no news or injury text, and no path of a player or the ball.
- `nba_rotations` starts in 2015-16. `hoops_tracking` starts in 2013-14 and has no games or minutes column.

## Schedule

Cameron, 2027-01-01: **collect nightly at 03:00 America/Chicago**. That is after the publisher's 15:00-22:30 UTC update window and after the evening games. Each line is one command; none needs an edit when a new season starts, except adding the season to `policy.json` before 1 November.

| When | Command | Fills |
|---|---|---|
| Daily, 03:00 America/Chicago | `run --season current` | this season's games, box scores, rosters, line-ups, on/off, shots, totals; from 1 November the new season's team texts as they read on 30 September; ids and photos when a new player appears. What an earlier season built on those ids is rebuilt too, from the files on disk |
| Daily, after it | `verify` | nothing; exit 1 names what is damaged or out of date |
| Backfill, by hand | `run --season <season>` | one older season from every approved source that covers it (about 60 MB a season in the lake). Run oldest first; a failed check keeps the last good data |
| When a season ends, after 1 August | `run --season <season>` | that season's final files and stricter checks |

Only one run may use a lake at a time; a second one stops with exit 4. Tell someone about any exit code but 0. The schedule collects data only: it never merges, deploys, or promotes a model, and it does not run until this factory is on `master` and Cameron has approved the checkout it runs from.

## Add a source

1. `python pipeline/data_factory.py new NAME` writes a module and a `planned` policy entry.
2. Read the source's terms. Put a summary and the link in `policy.json`. If they forbid the use, set `blocked` and stop.
3. Declare the table in `contracts.py` if none fits: what one row is, its key, its ranges, and `known_at`.
4. Write `parse`: `job.fetch` the bytes, return rows. Use `job.skip(reason)` for rows left out on purpose.
5. Write `checks` that compare with something independent, such as another source or a sum that must add up. "It has rows" is already checked.
6. Add tests for its own logic to `tests/test_data_factory.py`.
7. Set `pilot` with one batch and a size limit, and run it. Look at what was rejected and left out.
8. Have someone else review it. Then the owner decides whether to approve more batches.
