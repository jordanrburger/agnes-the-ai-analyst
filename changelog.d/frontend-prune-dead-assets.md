### Removed
- Nine orphaned web files (`_connect/*.html` setup snippets, `filter-state.js`, `metric_modal.js`, `metric_modal.css`) that nothing referenced. A new guard (`tests/test_web_asset_reachability.py`) fails CI on the next unreferenced template / JS / CSS file.
