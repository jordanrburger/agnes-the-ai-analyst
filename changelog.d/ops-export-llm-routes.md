### Added

- The ops export sends a new `llm_routes` table: the model each LLM tier (`light`, `standard`, `heavy`) resolves to, and for every workload and purpose seen in the last 30 days the model it routes to, its cascade model, why that model was chosen, and how many calls failed the format check or escalated. The table is sent only while `llm_model_routing` is on. With `llm_daily` it shows how much of a month's spend went to which model and why that model was chosen.
