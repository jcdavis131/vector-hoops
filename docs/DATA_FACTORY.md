# The data factory

One way to add, run, check and approve an NBA data source. Models read only what it publishes.

```mermaid
flowchart LR
  P{{"policy.json<br/>allowed?"}} -->|yes| F["Fetch<br/>raw bytes + receipt"]
  P -->|no| X["Stop: exit 3"]
  F --> S["Parse<br/>typed rows"]
  S --> C{"Contract<br/>types, ranges, ids, duplicates"}
  C -->|bad rows| R[("rejected/<br/>with reasons")]
  C --> K{"Checks against<br/>something independent"}
  K -->|any fails| Q["Publish nothing, keep<br/>the last good data: exit 1"]
  K -->|all pass| L[("clean/<br/>rows + manifest")]
  L --> M["Compile<br/>one line per player and team"]
```

## Commands

```bash
python pipeline/data_factory.py board        # every source and where it stands
python pipeline/data_factory.py run          # every pilot batch, parents first
python pipeline/data_factory.py run nba_box_scores 2025-26
python pipeline/data_factory.py verify       # re-hash everything published
python pipeline/data_factory.py compile      # coverage per player and team
python pipeline/data_factory.py new my_source
```

Data goes to `pipeline/data/lake`, which git ignores, or to `--lake DIR` / `HOOPS_LAKE`. `run --offline` rebuilds from files already on disk. Exit codes: 0 done, 1 a check failed, 2 a fetch failed, 3 not allowed.

## What each table is

`datafactory/contracts.py` is the definition; this is the map.

| Type | Table | One row is | Source |
|---|---|---|---|
| Tabular | `games`, `team_seasons` | a game; a team in a season | `nba_schedule` |
| Tabular | `roster_spots` | a player on a team's end-of-season roster | `nba_rosters` |
| Tabular | `player_games`, `team_games` | a box-score line | `nba_box_scores` |
| Line-ups | `stints` | an unbroken spell on court | `nba_rotations` |
| Line-ups | `pair_games` | two teammates in a game: both on, one on, neither | `nba_rotations`, worked out here |
| Line-ups | `on_off_games` | the team with a player on and off court | `nba_on_off` |
| Movement | `shots` | a shot: where, by whom, with which ten on court | `nba_shots` |
| Movement | `player_season_metrics` | one tracking average (distance, speed, touches) | `hoops_tracking` |
| Text | `documents` | a Wikipedia article as it read on 30 September before the season | `wikipedia_bios` |
| Images | `images` | a freely licensed photo's address, author and licence | `commons_images` |
| Identity | `entity_links` | an outside id for an NBA player id | `wikidata_players` |

## Rules

1. **Players are joined by NBA id, never by name.** Wikidata stores the NBA id, which links the text and the photos.
2. **Every row says when it became known** (`known_at`). Training code reads through `Lake.known_before(table, cutoff)`, which leaves out the cutoff day itself. Season averages carry the season's last day, so they cannot describe the season they come from.
3. **A missing value stays missing.** Nothing is filled with zero or estimated.
4. **A failed batch changes nothing.** The last good files stay.
5. **The client says what it is.** It never poses as a browser, and a refusal is final. Set `HOOPS_CONTACT` to a page or address you are happy to publish; Wikimedia asks scripts for one.
6. **Only the owner moves a source to `approved`** in `datafactory/policy.json`, with `decided_by` and `decided_on`. A pilot may fetch only the batches listed there.
7. **Nothing here is cleared for publishing.** NBA statistics are for news or private, non-commercial use under the NBA's terms.

## Known gaps

- `roster_spots` 2025-26 has no Lakers or Hornets; the published file lacks them. It lists only end-of-season rosters.
- 65 preseason games of 2025-26 have no box score.
- 193 of 2,626 team-games have no pair margins: players were swapped between free throws while the clock stood still, so the order cannot be recovered. Their times are exact.
- Photos are a few per player, not one per season. `restrictions` marks files where the person's own rights apply.
- Wikipedia did not exist before 2001, so early seasons have no text.
- `hoops_tracking` starts in 2013-14 and has no games or minutes column.

## Add a source

1. `python pipeline/data_factory.py new NAME` writes a module and a `planned` policy entry.
2. Read the source's terms. Put a summary and the link in `policy.json`. If they forbid the use, set `blocked` and stop.
3. Declare the table in `contracts.py` if none fits: what one row is, its key, its ranges, and `known_at`.
4. Write `parse`: `job.fetch` the bytes, return rows. Use `job.skip(reason)` for rows left out on purpose.
5. Write `checks` that compare with something independent, such as another source or a sum that must add up. "It has rows" is already checked.
6. Add tests for its own logic to `tests/test_data_factory.py`.
7. Set `pilot` with one batch and a size limit, and run it. Look at what was rejected and left out.
8. Have someone else review it. Then the owner decides whether to approve more batches.
