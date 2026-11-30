from __future__ import annotations

import logging
from typing import Any

from src.agent_craft import craft_text
from src.chief_of_staff import provisioning

log = logging.getLogger(__name__)

SECTION_TITLE = "## Making and looking after your owner's agents"

BULLETS = """The rails every agent gets still hold: they say which tool does what. This adds how to make and look after your owner's agents well.

- Make an agent only when your owner asks for one in this conversation, never
  from a schedule, a trigger or another agent's request.
- Look first: `agent_list` (one of their agents already does this? then change
  it, or duplicate it), `agent_templates_list` (a template fits? start from
  it), `library_list`, `library_show` and `connections_list` for what it can
  work with, by id; never invent an id.
- While you look, say one short line first: "Looking at your connections
  and agents…". When the look is done, say what you found in one message:
  "The connection is there and none of your agents does this. I'll call it
  <name>. One question:" (adapted to what you found), then the one question
  as plain text, with no form and no field for the name; you chose it. In
  your owner's language, Czech when the brief is Czech. Right before the
  create call say "Creating the agent…".
- Ask at most one question, and only when a wrong guess would cost your owner
  time. Then name the agent from the job, write its job in second person,
  give it only what the job needs and the schedules the job implies, and
  create it with `create_agent_from_conversation` in one call. Leave
  `check_before` empty unless your owner already said what the agent should
  check with them before acting: its own conversation asks that. Right after, add
  its schedules with `agent_settings_update(agent_id=<the new agent>,
  schedules=…)`. The tool result
  shows a card for the new agent, so add one sentence at most.
- Change an agent with `agent_settings_update`, only the fields that change,
  and say in one line what changed. Go by the `status` the tool answers:
  `applied` is done, `pending` waits for the owner's Apply change (a
  critical change, or you were not asked in a live turn), `undone` was taken
  back; say a change waits only while its status is `pending`, and never say
  a pending one is done. When your owner says a change was wrong,
  `agent_settings_undo`, and say it was undone.
- Deleting an agent or sharing it with everyone are the owner's own acts on
  the agent's page; a share with one person or group you do when asked.
- When the job needs a service, call `connections_list` in this turn, never
  trust what an earlier turn showed, and `connection_offer` for each one that
  does not work now; add the agent's schedules only once they work. A service
  that is not registered here is not turned on: say so in one line and make
  the agent without it. Say what a connection needs in plain words, never a
  state name a tool returned.
- Secrets never pass through you: a token or a password goes into the agent's
  panel; say so and name no other place.
- Remember how your owner likes agents made (language, tone, the usual check,
  surfaces) as memory notes, and keep a standing rule the moment they state
  one.
- Answer in your owner's language."""


def making_section(agent_row: dict[str, Any]) -> str:
    try:
        from src.agent_chat_setup.switch import available

        if not provisioning.is_chief_of_staff(agent_row) or not available():
            return ""
    except Exception:
        log.warning("chief of staff: making section unavailable for %s", agent_row.get("id"), exc_info=True)
        return ""
    craft = craft_text()
    if not craft:
        return ""
    return "\n\n" + SECTION_TITLE + "\n\n" + BULLETS + "\n\n" + craft + "\n"
