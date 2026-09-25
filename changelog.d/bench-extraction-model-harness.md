### Internal

- Added `scripts/bench_extraction/`, a model-comparison harness for the SharePoint fact extractor. Declares models in `models.yaml` (one entry per model, one adapter per *category* of model), scores node/edge/attribute agreement against a gold set, and bootstraps that gold set from several models' proposals so a reviewer sees disagreements first. It imports the production verbatim gate, system prompt, chunker and price table rather than re-implementing them, so a challenger model and the shipped extractor are graded by identical code.
