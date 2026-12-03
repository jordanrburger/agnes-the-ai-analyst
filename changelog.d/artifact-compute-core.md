### Internal
- A per-reader report's direct open now runs through one artifact compute core that owns every gate (version hold, view-as and person-session rules, budgets, admission, query slots and size limits), with no change to what readers get. A new metric, `agnes_artifact_viewer_ledger_accesses_total`, counts reads and writes of the per-reader result cache by the feature that made them.
