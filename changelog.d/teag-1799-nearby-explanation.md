### Added
- **Nearby artifacts say why each result is close.** Every result of
  `GET /api/artifacts/{id}/nearby`, the `artifact_nearby` MCP tool and
  `agnes artifact nearby` carries an `explanation`: the coverage as a
  percentage, the strongest pair of headings, up to six words or phrases both
  texts use, and one English sentence built from them, which the CLI prints
  under each result. It is computed from section text the caller can already
  read, without calling a model, behind the `better_search` switch.
