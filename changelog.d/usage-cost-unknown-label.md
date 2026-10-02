### Changed
- The usage pages no longer print a dollar figure for a model Agnes has no
  price table for (for example a non-Claude model in an uploaded session):
  the per-model row says "unknown (no price table)" and the total covers only
  the models that could be priced. An unrecognised Claude alias keeps the
  conservative estimate, and the spend cap is unchanged.
