# Vector Hoops

Vector Hoops is a basketball exploration site built around an embedding of NBA player-seasons. It combines an atlas, player comparisons and games such as Draft Night.

[Explore the site](https://hoops.dumbmodel.com) · [Methods](https://hoops.dumbmodel.com/methods) · [Status](https://hoops.dumbmodel.com/status)

## Model and limits

The site describes a 64-dimensional fingerprint built from 130 features per season; the current bundle covers 12,966 player-seasons. Similarity reflects the model's inputs, not an overall ranking of players.

The v5 champion was promoted with its promotion gate waived. A pre-registered reproduction attempt in October 2026 did not reproduce the champion. See the [protocol and results](docs/MTNN_V5_REPRODUCTION_PROTOCOL_2026-10-18.md) for the conditions and measurements.

## Repository

The root HTML files and `assets/` contain the site; `pipeline/` contains the model pipeline, and `tests/` contains tests. The [pipeline guide](docs/PIPELINE.md) describes matrix construction, training, promotion, export and verification.

The [Makefile](Makefile) defines `sync`, `test`, `lint`, `build` and `train` targets. Build and training can rewrite generated artifacts. Python 3.11 or later is specified in [pyproject.toml](pyproject.toml).
