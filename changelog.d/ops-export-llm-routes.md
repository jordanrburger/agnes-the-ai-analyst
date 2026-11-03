### Added

- The ops export sends a new `llm_routes` table: the model each LLM tier (`light`, `standard`, `heavy`) resolves to, and for every workload and purpose seen in the last 30 days the model it routes to, its cascade model, why that model was chosen, and how many calls failed the format check or escalated. With `llm_daily` this shows how much a month's spend went to which model and whether model routing is on.
