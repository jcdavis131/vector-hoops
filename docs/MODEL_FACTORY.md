# The model factory

One way to freeze data, train, retrain, and find out whether a new model is really better. It never ships a model: `promote.py` does that, when the owner says so.

```mermaid
flowchart LR
  L[("Data factory lake")] -->|only what was known<br/>before a date| D
  M[("30-season<br/>training matrix")] --> D
  D["Prepare<br/>frozen dataset, named<br/>by its content"] --> T["Train<br/>one recipe, 2+ seeds"]
  T --> R[("Run<br/>weights, maps, versions,<br/>hashes, validation scores")]
  E["Models trained<br/>elsewhere"] -->|add| R
  R -->|new data| T2["Retrain<br/>same recipe"] --> R
  R --> C["Compare<br/>how far did the map move?"]
  R --> J{"Judge<br/>is it better?"}
  J -->|proven| O["Owner decides<br/>promote.py"]
  J -->|not proven, worse,<br/>not comparable| X["Keep the old model"]
```

## Commands

```bash
python pipeline/model_factory.py prepare matrix            # the 30-season training matrix
python pipeline/model_factory.py prepare lake 2026-08-01   # the data factory, as known before a date
python pipeline/model_factory.py train search-winner DATASET --device cuda
python pipeline/model_factory.py retrain RUN NEW_DATASET --device cuda
python pipeline/model_factory.py add NAME FILE DATASET --trained-through 2021
python pipeline/model_factory.py compare RUN RUN
python pipeline/model_factory.py judge RUN [RUN]
python pipeline/model_factory.py board
python pipeline/model_factory.py verify
```

Models go to `pipeline/data/models`, which git ignores, or to `--store DIR` / `HOOPS_MODELS`. A stopped training goes on where it stopped when you run the same command again.

| Exit | Means |
|---|---|
| 0 | Done. For `judge`: proven better |
| 1 | `judge`: not proven, worse, or not comparable. `verify`: a file is damaged |
| 4 | Something is missing, busy or refused. The message says what |
| 5 | The command was not understood |

## The model

Each statistic is a token. Multi-head attention mixes them into one summary, which feeds two outputs: a map position (the embedding) and next season's statistics. A recipe in `modelfactory/recipes/` sets the size, the training and the weight of each goal.

```mermaid
flowchart LR
  S["Statistics of one<br/>player-season"] --> K["One token each<br/>value + measured or not"]
  K --> A["Multi-head attention<br/>layers x heads"]
  A --> V["Summary"]
  V --> P["Map position"]
  V --> N["Next season's<br/>statistics"]
  P --> G1["Goal: near the same<br/>player a year later"]
  P --> G2["Goal: near players<br/>of the same style"]
  N --> G3["Goal: close to<br/>what happened"]
```

## Comparing two maps

Two trainings of one recipe give maps that are turned and mirrored against each other, so their numbers cannot be compared directly. `compare` lines them up first.

1. Rows are matched by player and season.
2. Orthogonal Procrustes finds the best turn, fitted on the training seasons and measured on later ones. Maps of different widths are allowed.
3. Linear CKA and shared neighbours need no turn. They catch a misleading fit.
4. The result is shown beside two yardsticks: seeds of one recipe, and shuffled rows. **A change no bigger than the gap between seeds is luck.**
5. It names the players who moved most.

`retrain` also saves `in_parent_frame`: the new map turned to lie on the old one, so drawings made on the old map still read the same.

## Judging

- The question: rank every player of the next season by similarity. How high is the player themselves? Ties count against the model.
- The main score is mean reciprocal rank. It was chosen in advance; top-1 and top-5 are shown beside it.
- Both runs answer the same questions, and the 95% interval redraws whole players. "Better" needs an interval clear of zero.
- With one run, the opponent is the best free answer: the raw statistics, or fixed facts such as height, weight and draft slot.
- A run whose training seasons are unknown, or overlap the questions, is "not comparable".
- Training reports validation only. `--final` opens the test seasons, and every look is counted in `test-looks.jsonl`.

**Finding the same player is a weak goal.** On the 30-season matrix the fixed facts alone get top-1 0.88 on validation, more than any trained model here. Judge a model by the next-season error as well.

## Rules

1. Train at least two seeds. Without them nobody can tell a change from luck.
2. Training seasons start in 2021 or earlier, validation in 2022 and 2023, test from 2024 on (`seasons.py`).
3. One job at a time. The factory refuses a graphics card that is in use.
4. Data marked "unresolved" in its record may not be cleared for training. The owner decides.

## Known gaps

- The lake holds one finished season, so only the matrix and `rows` datasets can be trained on today.
- Style groups were made from all seasons, later ones included. Recipes give them little weight.
- There is no automatic search over recipes here. `herdmux` and the search script do that; bring their winners in with `add` or a recipe.
