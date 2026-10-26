### Fixed
- **Creating or editing an agent refuses a blank, overlong or garbled name, an
  overlong description and an out-of-range monthly token budget.**
  `POST /api/v1/agents` and `PUT /api/v1/agents/{agent_id}` (and
  `agnes agent create` / `agnes agent update`) answer `400 invalid_name` for a
  name that is blank, longer than 120 characters or contains line breaks,
  control or invisible formatting characters (such as a right-to-left
  override), `400 invalid_description` for a description over 500 characters,
  and `422` for a `token_budget_monthly` below 0 or above 2^63 - 1, which
  used to be stored (a negative budget blocked every run) or answer 500.
  `agnes agent create` and `agnes agent update` check `--budget` against the
  same range before calling the server. Duplicating an agent and creating one
  from a template clean the copied name instead of refusing it, and the
  agent builder trims a proposed name, leaves it out when line breaks,
  control or invisible formatting characters remain inside it, and keeps the
  rest of its proposal. Schedule names now also refuse the C1 control
  characters, the Unicode line and paragraph separators, and a leading or
  trailing line break that used to be trimmed away.
- **A second agent with a name of 100 or more characters, or a copy of one, is
  created instead of answering `409 slug_taken`.** The numbered slug
  (`...-2`) now shortens the name part so the number fits in 100 characters.
  Renaming a draft agent whose address is numbered moves it to the new name's
  unnumbered address when that one is free, also when the new name differs
  only beyond the shortened part.
