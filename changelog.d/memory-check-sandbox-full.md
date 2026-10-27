### Fixed
- **A memory check on a busy instance now waits for a free sandbox instead of
  ending `unverified` with "the chat engine failed".** When the instance's
  sandbox limit (`chat.docker_max_total_sandboxes`) is lower than
  `corporate_memory_v2.check_parallel_attempts`, or other conversations fill
  the host, the extra check attempts were refused a sandbox. Each refusal
  counted as an engine error, so two of them failed the attempt's position and
  then the whole check. A refused sandbox is now a wait: the attempt is tried
  again 15 seconds later, within the check run's time and budget. It is not
  counted as an error, does not hold back budget, and is not listed as a failed
  attempt. Separately, when several conversations start at once on a full host,
  each now frees a different paused sandbox; before, they could all pick the
  same one.
