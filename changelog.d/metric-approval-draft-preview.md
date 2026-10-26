### Fixed

- The metric approval preview now validates the draft the owner is editing (time column, conversion, predicates, dimensions, grains) instead of the metric row's stored values, so a metric mirrored from a semantic source without a time column can be checked and approved, and the preview warnings no longer claim predicates came from the metric's filters or that grains are empty when they are not.
