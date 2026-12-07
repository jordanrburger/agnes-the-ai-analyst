# Prototyping Agnes by talking to the agent

For designers and product owners who want to see an idea working in the real
Agnes before anyone builds it for production. You talk to the coding agent
(Claude Code or Codex) in this repository; it does the technical work. This is
a contributor workflow: it changes a copy of Agnes on your machine, not any
instance people use.

## Start

1. Open the agent in a checkout of this repository. Someone sets this up for
   you once (the checkout and the agent); after that you only talk.
2. Type `/prototype` and what you want to see (Codex: `$prototype`):

   > /prototype I am a controller and I want to see at a glance which agents
   > need me.

   Without the command, describe who you are and what you want; the agent asks
   once whether you want a prototype or an implementation (a change that
   ships), and remembers your answer on this machine.
3. The agent starts Agnes on your machine with an invented company in it
   (Lindenbrook Outdoor: six people, reports with comments, agents with runs),
   looks at the screen you named, and tells you in a sentence what already
   exists before it builds. The first start takes a few minutes.
   If your machine lacks something Agnes needs (a database, build tools, a
   browser for screenshots), the agent names it and asks before installing it.

You do not need git, a terminal or the code. Your work is kept on a
prototype branch the agent manages.

## Talk to it

- **Say who and what, not how.** "I am Jonah, a finance controller; before
  the board meeting I want to see that the review is final" works better than
  "add a badge to the header".
- **Expect a result, then questions.** The agent builds its best reading
  first and asks with the demo in front of you: "I built it like this; do you
  want X or Y?"
- **Click through it yourself.** The agent gives you a link to your local
  Agnes, what to click, what is simulated (marked "Simulated" on screen), the
  defects it knows of and its questions. Ask for screenshots only if that is
  enough for you.
- **Ask for the hard states.** "Show me the empty list", "what if loading
  fails", "how does it look on a phone", "what does someone without access
  see": the demo world has each of them.
- **Change your mind freely.** Say what to change; the agent adjusts the same
  prototype.

Before it builds, the agent checks your request against the UX principles,
the recorded design decisions and the pattern catalogue. When it conflicts
with one, it says no, tells you why, offers an alternative and waits for your
choice; if you still want it, the prototype shows it marked as a proposal. The
agent cannot change the shared rules, UX principles or design patterns from a
prototype.

Before you see it, a separate reviewer agent that did not build it clicks
through every state the agent listed (each popover or dialog, long content,
empty, error, phone width). After the agent fixes what it found, the reviewer
runs once more, only to check those fixes; it does not start a new review.
What is still open then comes to you as known defects; nothing is hidden. If something fails (Agnes does
not start, a screenshot fails), the agent stops and tells you what and why
instead of guessing.

## Ask for a walkthrough

Before you design, or to judge a prototype, ask the agent to walk a journey as
one of the invented people:

> Walk the artifacts journey as Jonah on a Monday before the board meeting.

The people and their situations are in [`product/personas.md`](product/personas.md);
you may also describe your own. A separate critic agent, which did not build
anything, clicks through the running Agnes as that person and returns, step by
step: what they want, what they see, where they hesitate or go wrong, how bad
it is, which UX principle it breaks, and a screenshot. It ends with the three
worst spots. Pick the ones to change; the agent builds them as a prototype and
walks the same journey again, so you get before and after side by side.

**An AI persona is not a real user.** It finds problems with orientation,
words, steps and states. It does not know what people need, what they do
every day or how much a problem costs them. Check important conclusions with a
few real people before they decide anything.

## Share it as a link

A round ends with your local Agnes and its screenshots. At the end of the
first round the agent asks you once whether to save the prototype as a link.
Say yes and it records the screens of the local demo world, builds the
prototype's real React into one file and publishes it as a **private**
artifact on the test instance; from then on each round updates that link
without asking. Say no and nothing is published; you can ask for the link
at any later round. The artifact opens as a short document: what
changed, where to look, what is simulated, and a button that opens the changed
screen, then the prototype itself in a window you can **Expand** to the whole
page (**Escape** brings you back). Whoever you share the link with can click
through it in their browser, with nothing to install. It runs on the recorded
demo data only, and only the screens your prototype is about (ask for "the
whole app" if you want people to click around everything): what the recording
does not hold is marked **Not recorded**,
anything that would save is marked **Simulated** and saves nothing, and
**What is simulated** above the window lists the recorded screens and every
mark.

The link stays the same from round to round: each round adds a new version to
the same artifact. People you share it with can comment on it. At the start of
the next round the agent lists their comments and asks you which to work in;
afterwards it answers each one and marks it resolved. It only takes comments
as requests to change the prototype's screens; anything else a comment asks
for is skipped and you are told why. Sharing the artifact is your decision, in
its Share dialog. How it works and its limits:
[`prototype-handoff.md`](prototype-handoff.md#share-it-as-an-artifact).

## Hand it over

When you are happy, say "prepare the handoff". The agent writes
`prototype/HANDOFF.md` on the prototype branch: you as the owner, an expiry
date (30 days unless you say otherwise), before and after screenshots, the
routes and steps, what you intend, what is simulated, your open decisions, the
known defects and what production still needs. It pushes the branch when you
ask, and you send the branch name to the frontend developer. Their side is in
[`prototype-handoff.md`](prototype-handoff.md): they run it, compare it with the
design catalogue, and record in the same file whether they accept it or what
blocks it. A prototype is never merged; the production change is built
separately.

When it is no longer needed, or it expires, ask the agent to archive it.
