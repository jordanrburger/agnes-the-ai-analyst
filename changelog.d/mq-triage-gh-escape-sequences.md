### Internal
- **`scripts/ci/mq_triage.py triage` works again on GitHub CLI 2.97 and newer.**
  Newer `gh` refuses to print job logs that contain terminal escape sequences, so
  every triage of a failed merge-group run stopped with an error. The script now
  passes `--allow-escape-sequences` when the installed `gh` supports it and strips
  every terminal control sequence and control character from the log lines it parses
  and prints.
