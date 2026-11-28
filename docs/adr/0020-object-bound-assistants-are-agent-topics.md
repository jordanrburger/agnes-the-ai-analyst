# ADR 0020: An object-bound assistant is a built-in agent, and each object is one of its topics

Status: proposed (2026-11-23, asked for by Zdeněk Šrotýř, the product owner; not decided). Facts checked against `main` at `5e7fd49c8f` on 2026-11-28.

## Context

Agnes has several assistants that each work on one object. Each is a chat profile with its own binding and its own UI:

| Assistant | Profile | Where it lives today |
|---|---|---|
| Workflow designer | `workflow-designer`, bound to `{artifact_id}` (`app/chat/workflow_designer.py`) | A window on every tab of the workflow page, opened with **Ask the designer** (`web/src/features/workflows/DesignerBubble.tsx`), that frames `/chat?embedded=1&workflow=…&propose=1`; it docks at the bottom or on the right and resizes, and covers the screen only on a phone; one conversation per workflow, kept out of the rail (`RESUMABLE_PROFILES` in `app/chat/profiles.py`) |
| Artifact discussion | `artifact-discuss`, bound to `{artifact_id, ask}` (`app/chat/artifact_chat.py`) | Full page `/chat?artifact=…` |
| Data app discussion | `data-app-discuss`, bound to `{data_app_slug}` | Full page `/chat?data_app=…` |
| Data app ask | `data-app-ask`, bound to `{data_app_slug, tab_id}` | A tab on the data app page |
| Agent builder | `agent-builder`, bound to `{agent_id}` | The builder on `/agents` |

Each of them answers the same questions on its own: where the conversation is kept, how a person finds it again, how history works, whether it can open full size, and how unread replies show. On 22 and 23 Nov 2026, Zdeněk tried the workflow designer on zs-test and raised three points:

- the "New conversation (the current one becomes the earlier one)" button is unclear;
- the designer cannot open in a full window;
- it is not clear where the agent lives.

He proposed that the designer be an agent, that each workflow be one of its topics, and that it work the same way everywhere.

The designer has changed since then. That settles part of the first two points, but not the third:

- **Start over** replaced "New conversation" and "Show earlier conversation" (Workflows v2, #8464, 27 Nov). It clears the designer's context inside the one conversation: a **Context cleared** line is drawn and the messages above it stay to read. A new conversation starts only when the old one can no longer continue (`web/src/routes/chat.tsx`, `web/src/features/chat/useWorkflowSession.ts`).
- The window docks at the bottom of the page or on the right, and can be made taller or wider (TEAG-2455, #8012). There is still no full-size view on a computer.
- The conversation can still be found only from the workflow's page.

Agnes already has both building blocks:

- **Agent Topics.** A topic is a lasting conversation a person keeps with one agent, one per matter. It is a `chat_sessions` row with `agent_thread='topic'` (migration 0341). It has API routes (`app/api/agent_topics.py`) and is private to the person. It can be closed and reopened, and an agent has at most 20 open topics by default (`agent_conversations.max_open_topics_per_agent`). The rail lists topics under their agent, and a topic opens on `/agents?open=<agent>&session=<topic>`. The feature sits behind the `agent_topics` switch, which is off by default and needs `agent_conversations`.
- **A built-in personal agent.** "My artifact agent" is an ordinary agent profile:
  - a job creates it per person on first use, with a deterministic id (`src/personal_agent/provisioning.py`);
  - it cannot be shared (`409 personal_agent_not_shareable`) or deleted, only paused;
  - it has its own settings page and sits behind the `personal_artifact_agent` switch.

## Decision (proposed)

1. **One built-in agent per kind of assistant.** An object-bound assistant becomes a built-in personal agent, one per person per kind: "Workflow designer" first, and later the artifact and data app assistants. It is provisioned the way "My artifact agent" is: created on first use, with a deterministic id, not shareable, not deletable, only pausable.
2. **One topic per object.**
   - Each object a person works on with the assistant is one Agent Topic of that agent, keyed by the object (for the designer, the workflow's artifact id).
   - Opening the assistant on an object opens that topic, or creates it.
   - **Start over** clears the context inside the topic, as it does in the designer today. When a conversation can no longer continue, its topic is closed and a fresh one opens for the same object. The object's closed topics are its history.
3. **One conversation, two views.** The window or panel on the object's page embeds the topic. The same topic opens full size under Agents. The designer's own lookup of its newest conversation, and its own replacement when one cannot continue, give way to the topic.
4. **Authority does not grow.**
   - The assistant proposes, and the page applies the change with the person's own web session, as the workflow designer does today: on the workflow page it changes the person's unsaved copy and never saves, and for a service workflow the page checks and applies its operations with the person's own sign-in (TEAG-2455, #8012).
   - A built-in assistant agent has every mode set to `all` and runs for its owner, so it acts as the person's plain identity (the owner exception in `app/api/broker.py`, `docs/agents.md`). That is the same reach the profile chat has today, and never more.
   - Admin-only changes, such as a service workflow, still go through the page with the person's session.
5. **Move one at a time.** Start with the workflow designer. Its existing designer sessions become closed topics of the new agent, or stay readable as history. The other assistants follow one by one, each in its own change.

## Considered options

- **Keep the profiles and fix each UI on its own.** This is what the designer has done so far: the button became **Start over**, and the window docks and resizes; a full-size view is still missing. It is cheaper now, but it keeps five mechanisms for the same thing, and every new assistant adds a sixth.
- **One shared assistant panel over profile chats, without agents.** It unifies the look, but not where the conversation lives: there is no rail entry, no topics, no unread state and no full-size view under Agents.
- **Assistant = built-in agent, object = topic.** This is the proposal. It reuses what exists and gives a person one place to find every assistant conversation.

## Consequences and open questions

- **Switches.** `agent_conversations` and `agent_topics` are off by default. Built-in assistants need them on wherever they are used: either they turn on together with the assistant, or built-in assistants do not depend on them.
- **The topic limit.** At the default of 20 open topics per agent, a person who designs many workflows hits the limit. Options: auto-close the topics of objects not touched for some days, or exempt built-in assistants.
- **The rail.** Topics per workflow in the Agents rail can crowd it. Show only recent topics, or group them under the object kind.
- **Embedding.** It is not yet checked that a topic opens embedded (`/chat?embedded=1&session=<topic>`). It has to be checked before step 3.
- **The unsaved copy.** The designer accepts the person's unsaved copy only in a designer session bound to that workflow (`for_session` in `app/chat/working_copy.py` checks the profile and `profile_subject_id`). A topic carries neither today (`create_topic` in `src/repositories/agent_conversations_pg.py`), so a designer topic needs that binding before step 3.
- **Edits from the full-size view.** The embedded designer gets the unsaved copy from the workflow page around it (`web/src/features/chat/useWorkflowBridge.ts`). Under Agents no page holds one. Either the full-size view only discusses, or it hands its proposals back to the workflow page.
- **One open topic per object.** Reopening a closed topic from the rail (`web/src/chrome/history/RailAgents.tsx`) checks only the open-topic limit (`update_topic`), so an object could end up with two open topics. Reopening has to close the object's other open topic, or be refused.
- **Collaboration.** Topics stay private, so two people on one workflow each have their own topic, as with designer sessions today.
- **Cost.** LLM spend moves from chat accounting to the agent's budget. Budgets and usage pages must show it under the assistant.
- **Words.** The glossary needs a term for a built-in assistant agent. "An agent is not a topic" (`app/user_docs/agent-conversations.md`) stays true.
