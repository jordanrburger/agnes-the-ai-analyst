/* =====================================================================
 * agent_mark.js — the 20px tile saying WHICH agent answered.
 *
 * The conversation list is drawn in three places (chat.js on /chat,
 * rail_history.js on every other page, and Jinja on /chats) and before this
 * they agreed on nothing about the agent: the rail could not name one at all,
 * /chat named only the ones you had built yourself, and /chats named a DELETED
 * agent as the default one. This is the shared owner of the answer for the two
 * JavaScript ones, alongside js/components/chat_row_menu.js which does the same
 * job for row actions. /chats renders the same markup server-side and does NOT
 * load this file — chats_page.js only mutates rows it was given and never
 * rebuilds the agent cell, so the shared thing there is
 * `app/chat/agent_display.py`, which both surfaces read from.
 *
 * Two registers, and the difference is deliberate:
 *
 *   • a NAMED agent wears its own initials in the agent accent — letters,
 *     because that is what tells two agents apart at a glance;
 *   • the DEFAULT agent wears a neutral glyph — no letters, because there is
 *     no specific agent to name. It is the plain chat, and it is also the
 *     COMMON case, which is why it takes the quieter of the two registers.
 *     Badging the ordinary case in the loud one is how a badge stops being
 *     read.
 *
 * The monogram is NOT derived here. `agent_initials` arrives on the wire from
 * `app/chat/agent_display.py`, so the rule that survives emoji, one-word names
 * and non-Latin scripts has ONE implementation rather than a Python copy for
 * the Jinja surface and a JavaScript copy for these two.
 *
 * Exposes ONE global so a classic script and an ES module can both use it:
 *
 *   window.agentMark.el(session)          -> HTMLElement (the tile; empty
 *                                          when there is no agent to name)
 *   window.agentMark.label(session, brand) -> string             ("" = say nothing)
 *
 * `session` is a row from GET /api/chat/sessions: it needs `agent_name`,
 * `agent_initials`, `agent_is_default` and `agent_deleted`.
 *
 * A conversation that predates `chat_sessions.agent_id` arrives with the
 * DEFAULT flag and no name — correctly, since before that column there was one
 * chat and it was the default one — so it wears the default mark like any
 * other. What gets an EMPTY tile and an empty label is only a row nothing can
 * be said about at all; `register` returns null there so a caller can tell
 * that case apart. (A /skills Preview's scratch session used to land here too;
 * it is now filtered out of the list entirely — `is_hidden_session`.)
 *
 * Loaded with `defer` (not a module) wherever a conversation list is drawn.
 * ===================================================================== */
(function () {
  "use strict";

  /** The neutral glyph, from the vendored Lucide sprite injected by
   *  icon_sprite.js. A <use> reference rather than inline path data so the
   *  mark cannot drift from the icon set, and so an icon created before the
   *  sprite lands still renders the moment it does. */
  function glyph() {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "agent-mark-ico");
    svg.setAttribute("aria-hidden", "true");
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#sparkles");
    svg.appendChild(use);
    return svg;
  }

  /** Which of the three tile styles a row wears, or null when there is no
   *  agent to name. The one place that decision is made.
   *
   *  `agent_is_default` is checked BEFORE the name, because a conversation
   *  from before `chat_sessions.agent_id` existed has the flag and no name —
   *  and it is the default agent's, since back then there was one chat and it
   *  was that one. Keying on the name alone left every pre-agents conversation
   *  with a blank where its mark should be. */
  function register(session) {
    if (!session) return null;
    // Tried and failed to read the agent. Not the default — that would be a
    // confident claim built out of a failed query — and not silence either,
    // which means "this predates agents". Its own answer: we do not know.
    if (session.agent_unresolved) return null;
    if (session.agent_deleted && session.agent_name) return "gone";
    if (session.agent_is_default) return "default";
    if (!session.agent_name) return null;
    return "named";
  }

  /** The tile.
   *
   * A row with no agent to name gets an EMPTY tile rather than no tile: the
   * mark is a fixed slot the title flexes against, so omitting it entirely
   * pulls that one title 27px left and the list grows a ragged edge down its
   * own left side. The placeholder claims nothing (no fill, no glyph, no
   * letters) and keeps the rhythm. Callers that need to know whether there IS
   * an agent ask `register`, which still answers null. */
  function el(session) {
    var kind = register(session) || "none";

    var span = document.createElement("span");
    span.className = "agent-mark agent-mark--" + kind;
    if (kind === "none") {
      span.setAttribute("aria-hidden", "true");
      return span;
    }
    // The row's own label already names the conversation and the header names
    // the agent in text, so the tile is decoration to a screen reader rather
    // than a second, terser copy of the same fact.
    span.setAttribute("aria-hidden", "true");

    // Letters for a specific agent; the glyph for the default one — and also
    // for a named agent whose monogram came back empty, which the server does
    // for a name carrying no identity of its own (an emoji, punctuation). An
    // empty tile would read as a rendering failure.
    var mono = kind === "default" ? "" : (session.agent_initials || "");
    if (mono) {
      span.textContent = mono;
    } else {
      span.appendChild(glyph());
    }
    if (kind === "default" || session.agent_id) {
      span.dataset.agentAvatar = session.agent_id || "";
      span.dataset.agentAvatarKind = kind;
    }
    return span;
  }

  /** What to CALL the agent in running text.
   *
   * `brand` is the instance's own short name, which is what the default agent
   * is called: its row is literally named "Default", which answers "who am I
   * talking to" with the mechanism. Callers read it off the rail's
   * `data-brand-short`, so a rebranded instance says its own name here.
   *
   * A deleted agent keeps the name its owner gave it and says that it is gone.
   * The alternative — falling back to the default agent's label, which is what
   * /chats used to do — states something false about who answered using
   * information we still have. */
  function label(session, brand) {
    var kind = register(session);
    if (!kind) return "";
    if (kind === "default") return brand || "Agnes";
    if (kind === "gone") return session.agent_name + " · removed";
    return session.agent_name;
  }

  /** The instance's own short name — what the default agent is called.
   *
   * Read from the DOM rather than passed in, so the two list renderers cannot
   * disagree about it. `.rail[data-brand-short]` is present on every rail page;
   * `#chat-agent-select[data-brand]` is /chat's own copy, which predates this
   * and still feeds the picker. "Agnes" is the same last-resort default the
   * templates use, and `get_instance_brand_short()` always resolves to
   * something, so this is a belt on a brace. */
  function brand() {
    var rail = document.querySelector(".rail[data-brand-short]");
    if (rail && rail.dataset.brandShort) return rail.dataset.brandShort;
    var sel = document.getElementById("chat-agent-select");
    if (sel && sel.dataset.brand) return sel.dataset.brand;
    return "Agnes";
  }

  /** "Open Q3 churn by segment — Delivery Health". The tile is `aria-hidden`,
   *  so this is where the agent reaches a screen reader, and it is also the
   *  row's hover title: a monogram is a recognition aid, and the thing it
   *  stands for has to be one hover away. */
  function describe(session, conversation) {
    var who = label(session, brand());
    return who ? conversation + " — " + who : conversation;
  }

  /** The same mark for an AGENT row rather than a conversation.
   *
   * /agents draws a card per agent and used to give every one of them the same
   * generic robot tile — so the agent you had just learned to recognise as "DH"
   * in your chat list was unrecognisable on its own page. One agent, two
   * appearances, which is one too many.
   *
   * `agent` is a row from `GET /api/v1/agents`: `name`, `initials` (derived
   * server-side, same rule as a session's) and `is_default`. */
  function forAgent(agent) {
    if (!agent) return null;
    return el({
      agent_id: agent.id || "",
      agent_name: agent.name || "",
      agent_initials: agent.initials || "",
      agent_is_default: !!agent.is_default,
      agent_deleted: false,
    });
  }

  /** What to CALL an agent on its own card.
   *
   * The seeded default row is literally named "Default", which answers "who is
   * this" with the mechanism — and the chat header has called it by the
   * instance's name since agent identity shipped. Two names for one agent is
   * how a person ends up believing there are two. */
  function agentLabel(agent) {
    if (!agent) return "";
    if (agent.is_default) return brand();
    return agent.name || "Untitled agent";
  }

  window.agentMark = {
    el: el,
    label: label,
    register: register,
    brand: brand,
    describe: describe,
    forAgent: forAgent,
    agentLabel: agentLabel,
  };
})();
