### Internal
- **Pages that have both a React head and a `/_legacy` Jinja twin are now
  listed in `web/mirrors.json`.** An edit to either head, or to a stylesheet
  both load, prompts the editing agent with the other head and the command
  that compares the pair; `tests/test_frontend_mirrors.py` fails a flipped
  page that is missing from the list or an entry that names a file that is
  gone.
