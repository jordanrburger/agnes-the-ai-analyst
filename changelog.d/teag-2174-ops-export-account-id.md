### Added
- **The ops export shows who spent how much and who hit the daily spend cap.** The new table
  `llm_user_daily` holds the calls, tokens and cost per day, account, workload and model for human
  accounts. `llm_calls_recent` gets an `account_id` column. Every refusal by the per-person daily
  spend cap is recorded (time, account id, cap, amount spent that day, surface, chat engine) and
  exported as `cap_refusals_recent`. The account id is the instance's internal user id; no e-mail
  address leaves the instance. The fleet tables need the **Ops export tables** workflow run after
  the matching `agnes-fleet` change merges.
