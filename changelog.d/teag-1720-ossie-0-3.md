### Added
- **Semantic models in the current Ossie schema (0.3.0).** With the `semantic_ossie_0_3` switch on
  (`semantic_layer.ossie_0_3_enabled`, off by default), an admin can import a model from the Power BI or
  other Ossie converters. A file the Power BI converter writes, labelled 0.2.0 but with the model at the root, is read as 0.3.0. Models in 0.2.0 keep working unchanged, with the switch on a wrong `version` names the
  versions the instance accepts, and an expression in DAX is kept as a readable definition and
  never run locally. A document that carries its extensions as `nonportable_extensions` (the current upstream form) is accepted. `agnes semantic-model validate` checks both versions offline. `get_semantic_schema` reports the schema version it serves.
- **Re-reading stored models after a translator change.** Each semantic model records the translator version that produced it, and a source sync re-reads models stored by an older one from their original text.
- **The portable SQL of 0.3 runs locally when it passes the SQL gate.** A metric written as `expression.sql` or as an `OSSIE_SQL_2026` entry in `dialects` is calculated like an `ANSI_SQL` one; if the gate refuses it, it stays a definition.
\n