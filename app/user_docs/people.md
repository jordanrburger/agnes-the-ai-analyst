---
title: People
summary: Find who is who, whom they report to, what they answer for and which agents they run; write your own Job Description; let an agent lead a unit; declare Capabilities and confirm when someone helped you.
section: Getting started
order: 18
requires: people
---

[People](/people) is where everyone signed in finds a colleague: where they sit
in the company, whom they report to, what they answer for, which agents they
run and how many people those agents helped. It shows what the directory and
the agents already know. It never changes who may reach what: access still
comes only through groups.

The directory itself, where people sit and whom they report to, is imported by
an admin from the system that knows the organization, usually HR. A person the
import does not know appears as **Not in the directory**: they have a card, but
no unit and no manager. Each field is decided on its own: an admin edit wins,
then the first source in the source order that has a value for the field, then
directory sync fills what is still empty. An empty value means unknown, so the
next source fills it, unless an admin set that source to hold the field even
when empty.

Everywhere People names a person it uses one name: the name on their {{ brand }}
account, else the name the directory has for them (an import, the identity
provider or an admin's correction), else their email.

## Team, Whole tree and List

One page, three tabs under the title **People**: **Team**, **Whole tree** and
**List**. Team and Whole tree are the two shapes of the Org chart; the List is
the same people as a table. People opens first on **Team**, on your own team,
while **Whole tree** and **List** open on the whole company. {{ brand }} remembers whether you last used the Org chart or the List in this
browser (the Org chart opens as Team), and a phone always opens the List.
Switching tabs keeps your choices, the unit and the person you were looking
at, but not the words you typed in the search. **Team** shows one team at a
time, so it does not show a Highlight, a unit picked under Who or
**Start chart here**; it keeps them, and they are back when you pick
**Whole tree** or **List**. A whole tree you started from a person opens from
that person again, whichever team you looked at on Team.
An old link such as `/people/units`, `/people?view=units&unit=…`, a focus-view
link or one that names a view (`group=leads`) lands in the right tab with the
same choice made.

The tabs share one toolbar under the tab switch, in the same place on each, so
the page does not move when you change tab. It has one search, **Find a person,
unit or group**, and one **Display** button. The button says what is applied,
such as **Display · My unit · Groups**, and a dot marks it when that is not the
default. Display offers only what the open tab can show: on **Team** that is
**Include agents** alone, and the button reads **Display**. On **Whole tree**
and **List** it holds, from the top:

- **Who** picks whose cards or rows to show: **Whole company**, **My unit**, or
  **A unit…**, which shows a field where you type to find the unit (the unit and
  the units below it). On the List it also offers **Not in the directory**, the
  accounts the directory does not know yet. **Include agents** adds the agents
  you may see; it is on by default, and a highlight that always shows agents
  says so beside it. If you are in no unit, **My unit** on the List says so and
  offers **Show the whole company**.
- **Light up** has a switch for each highlight: **Leads**, **Agents**,
  **Groups**, **Agent questions**, **Coverage gaps**, **Away** and, for an admin
  with admin rights active, **Needs fixing**, each with a line on what it shows.
  Turn on as many as you like: a card or row lights up when it matches any of
  them, and **Display** names what is lit ("Leads, Agents, Away"). Each switch
  turns off on its own; with none on, nothing is highlighted. With **Groups**
  on, the groups to colour open right under its switch (see [Groups](#groups)).
- **Levels shown**, on Whole tree while Who is **Whole company** and nothing is
  lit, sets how many levels open (2 to 5, 3 by default). A unit or a highlight
  opens the way to its people by itself, so the choice is not offered then.
- **Reset to default** puts back what the tab offers: **Whole company**, no
  highlight, agents included and 3 levels.

On the List, Who narrows the rows and a Highlight keeps only the people it
picks and adds a column that says why: the groups, how many questions agents
asked, the gap, until when someone is away, or what needs fixing. With several
lit, the List keeps everyone any of them picks, adds each one's column and a
**Lit for** column naming which ones picked the row; on the Whole tree, a lit
card carries a small label for each highlight it matches. The Groups and Needs fixing lists are
built from the groups and the reporting lines, so they show only the person,
the reason and the unit. On the Whole tree, a Highlight opens the
way to them. On the Org chart the search lists matching people, units and
groups as you type; on the List it lists units and groups and your words narrow
the rows. Use the arrow keys and Enter to pick one. Picking a unit sets Who,
picking a group colours it. Press `/` to jump to the search, unless you are
typing in another field. When nobody on the List matches, **Clear search and
filters** (or **Clear search**, **Clear filters**) empties the search and puts
Display back to its defaults, as **Reset to default** does. Your choices are in
the address, so a copied link opens the same chart or list.

### The Org chart

The Org chart has two tabs, **Team** and **Whole tree**, and opens as
**Team**: three rows, never wider than one team. It opens on your own team:
your manager above you, you in the middle and the people who report to you
below, wrapped into rows. Click a card and that person moves to the middle
with their manager and their reports. Click the manager's card, or a name in
the line of names above the chart, to go back up. **Back to the top** shows the
person at the top of the company and everyone who reports to them, and
**Show my team** brings you back. Back to the top is offered whenever it shows
more than you see: not when you are the only person at the top yourself. If the reporting lines do not hold you, Team
opens at the top. The person in the middle carries their agents as small chips inside
their card and **Details** opens their panel; the cards below count their
reports and agents; when a person has more agents than fit there, **+N more**
opens their branch in the whole tree. People at the top of the company with no
manager in the directory are listed under **Also at the top**. Agents whose
accountable person is not in the directory
have no place in the chart, so they wait in **Agents with no owner** beside it.
Picking a unit or a group in the search, **Start chart here** and a link that
names a highlight or a unit open the whole tree, and the **Whole tree** tab
becomes the selected one. Display never changes the tab: on **Whole tree** you
stay there while you change Who or turn highlights on and off.

#### The whole tree

The whole tree shows who reports to whom from the top, plain cards joined by thin
lines. A card shows the person's name and role; rest the pointer on it for
their unit and the rest. It opens on your line: each person above you and
you, with a quiet **7 more** beside each of them in place of their
peers, so the top and your card fit on screen; click it to show those peers.
The line down to your card is the only one drawn in colour, your card has a
coloured edge and says **(you)**. The numbers on the bottom edge of a card say
how many people report to that person and, beside the agent mark, how many
agents they are accountable for; click them to open or close what is under the
card. Filled numbers mean the card is closed. A person's agents hang under
their card as a short list of names. What a card says follows the zoom: zoomed
out it is the name and role in a smaller box, zoomed far out the name alone,
so more of the company fits, and at normal size the box also holds the
unit, the email and an absence. If
you are not in the directory yet, it opens from the top and says so.

With a Highlight on, the chart opens the way down to each card it picks and
fits them on screen: the people on the way stay, their other colleagues fold
into one **N more**, and every card the Highlight does not pick is
faded, an **N more** too unless a match is among the people it
folds. A card says how many matches sit under it ("7 agents
below"), and a line above the chart's bar says how many there are in the company,
in the unit, or from the person the chart starts at down. A Highlight with more than
200 matches opens the first 200, then **Show the next N**. **Collapse all**
returns to the highlight's paths and **Expand all** opens everything. **Needs fixing** marks people
whose manager is not in the directory, who sit in a reporting loop, whose
account is deactivated, whom directory sync stopped reporting, or who are alone
at the top with no manager and nobody under them, and agents whose accountable
person is not in the directory; each card says why. A manager left out on
purpose by the People settings does not count.

**Agent questions** marks the people agents asked in the last 7 days: a card says "12
questions this week" and is tinted darker the more it got (on the List it keeps
those people, most questions first, and each row says how many). A question counts for everyone it was
handed to, so it stays with the person first asked after a handover. **Coverage gaps** marks the gaps in who covers
whom: an agent without a backup, an agent whose owner is no longer active (admins
only), a person whose Responsibilities have no backup, and a person who is the
only one holding a topic; each card and each List row says which. Both are for everyone and show
only agents and Capabilities you may see.

**Away** marks the people who are away today, from the approved absences your
admin imports from the HR or leave system: each card says until when ("Away
until Fri 28 Nov"), and on the List it keeps those people with an **Away until**
column. Whatever the highlight, a card carries a small grey **Away** mark while
the person is away today. Away says only that someone is away and until when,
never why. People whose absences are not imported show nothing.

The chart has one bar above it: **Expand all** and **Collapse all** (which returns to your line) on the left and **Export…** on the right. **Expand all** opens branches level by level up to
about 150 cards, keeps the card you were looking at where it was on screen, and
then says "Showing N of M people" with **Expand more**. When the chart starts
from someone else (**Start chart here** in a person's panel), a **From:** chip
names them and its × goes back to the top; **Up to** and their manager's name moves the start one
level up, so you can climb the line above them a step at a time.

The chart is a canvas, never a page that scrolls sideways: drag it to move
around, pinch or hold Ctrl (Cmd on a Mac) and scroll to zoom, and use **−**,
**+**, **Fit** and **100%** on the chart itself (to find your own card, search for your name); the minimap beside them
shows where you are and a click on it moves there. **Export…** opens a dialog:
PNG or SVG, the whole chart as it is open, only what is on screen, or the branch
from the selected card, with or without agents and photos, only the highlighted
cards with the path to them, and a transparent background for a PNG. With
**Groups** lit, the picture keeps each card's group dots in their places and adds
a key under the chart that names the group of each colour with its member count,
so a printed or shared copy says which colour is which. A choice
that cannot run says why (a chart too large for a PNG, a branch with nobody
selected); to get a PDF, print the SVG.

An agent is a row with its face and name under the person who answers for it
(rest the pointer on it to read "Accountable:" and their name), and an
agent that leads a unit keeps a card and sits in a dashed frame marked **Agent-led**. The numbers on a
card's edge say how many people report to it and, with agents shown, how many agents
the person is accountable for that you may see (agents never count as reports);
opening it loads them, and **Show N more direct reports** loads the rest of a
branch you only see part of. A large top of the company comes fifty cards at a
time, the biggest branches first, with **Show N more at the top**. **Find a
person** opens the way down to that person, marks their card and opens their
panel, and Back returns to where you were.

The chart is one stop for the Tab key and the arrow keys follow the drawing: Up
goes to the person's manager, Down to the first person who reports to them (it
opens a closed card first), Left and Right move between colleagues who share a
manager, Shift+Up closes an open card and Enter opens the person's panel.

### The unit panel

A unit in a person's or an agent's panel opens the unit's panel instead of
filtering. It shows the unit's **lead** (the person placed in the unit whose
manager is outside it; with several, the one with the most reports inside it,
and when they tie it says it is unclear and names them), how many people and
agents are in it or below it, the **Responsibilities** from their Job
Descriptions, **Agent questions** (questions agents asked them in the last 7 days and the
median time to an answer), **Coverage gaps**, the people, sub-units and agents,
and what they **own** that you may open (artifacts, data apps, Metric Owner
metrics, decision and curated domains); what you may not open is only counted.
A click on a row moves the panel to that person, agent or unit, and **Filter by
this unit** at the top of the panel sets **Who** to that unit. The open unit is part of the address. A unit an agent leads opens the same way, names its lead agent and the agent-led units below it, and a bare name that several units share asks you to choose by path. The search box over a unit's Responsibilities looks through all of them, also when the panel lists only the first 100. When a list in the panel has more than six entries it has a search box. An agent session sees only what it may open itself.

### The person panel

A click on a person's card in the chart, or on a row in the List, opens their
panel beside it instead of a new page: whether they are away ("Away until Fri
28 Nov", their last day away, or "Away 1–5 Dec" for an absence in the next two
weeks), their unit, title and email, whom they report to, what colleagues can come to them for (their Responsibilities, right under the
details, or a line saying they have not written them yet), their Capabilities, who reports
to them and who shares their manager (their colleagues, up to 20), and the agents they answer
for; **Show all N** opens the rest of a list in place, and a list of more than six has a search
box. If the colleagues of someone cannot be read, the panel says so and a click tries again.
Click a name in the panel to move
to that person. The actions sit at the top of the panel, beside ×: **Ask ‹agent›**
when they have an agent shared with you, the **Open profile** icon for their
full page, and in **⋯** **Start chart here** (only for someone in the
directory) and **Report a correction…**, which opens the correction form right
there. Esc or × closes the
panel; the open person is part of the address, so a link or Back brings it back.

An agent's card or row opens the agent's panel the same way: what it is for,
who answers for it, the agent it sits under, the unit it leads and the agents
under it (a click moves the panel to that person or agent) and its first
Responsibilities. **Ask** it and the **Open agent** icon, at the top of the
panel, show only for an agent that is yours or shared with you; for any other
the panel says who can ask it, and an admin gets **Manage in Admin** in **⋯**. When someone has an agent shared with you,
their panel offers **Ask** it too, and their agents open in the panel.

**My card** in the header opens your own card. A **private agents** number shows
only on your own card and to an admin with admin rights active; on anyone else's
card there is none, so nobody learns that a colleague has private or draft
agents.

## Groups

A person's **Groups** row lists the access groups they are in, as chips, on
their panel, on their profile and on the hover card: up to three, then **+N**
for the rest. A chip opens the **group page**: the group's name, where it comes
from (a manual group, a directory sync, an identity provider or, for a group
made from a unit, **Directory**) and its members as People rows. A group made
from a unit also says which unit it follows, "Sales and below" or "Sales only",
and links to that unit in the List; see [Admin guide: people, groups and
access](/documentation/admin-access). **Groups** in the **⋯** menu of People opens the list of every
group you may see, with a search box and a member count; the groups are also
reached from the chips. **Groups** under **Light up** in **Display** colours groups on the Whole tree and the List. On
the Whole tree each person's card shows a dot per coloured group they belong to
(up to four, then **+N**; hover a dot for the group's name), each colour always
in the same place on the card, and cards outside every coloured group fade.
Cards carry no unit colour, so a colour on a card always
means a group. In **Display**, under the **Groups** switch, one line says how
many groups are coloured; **Choose groups** opens the list, where each group has
its own switch with its colour and member count (with more than six, a search
box filters them), and **Add a group…** adds one with a search. A group in a
link that you can no longer see shows as **A group you can’t see**; switch it
off to stop colouring it. A slim key under
the toolbar, on the Whole tree and the List, names each coloured group with its colour and member
count; on the Whole tree, hover a group in it (or move to it with Tab) to light up
only its members. A group you switch off stays in Display, and the other groups
keep their colours. At most eight groups are coloured at once:
**Add a group…** says so when eight are on, and a ninth picked in the search
shows a message instead. To begin with they are your own groups; if you are in
no group, nothing is coloured until you add one. A very large group colours its
first 2,000 members and says so ("first 2,000 of 3,214 members"), and the List
count then ends in **+**. On the List,
the Groups highlight keeps only the members of the coloured groups and adds a
**Groups** column. The groups are in the address (`?hl=groups&groups=ID,ID`).

Who sees which group:

- **Everyone** never shows, and neither does a group of service accounts.
- The **Super admin** group, and, in super admin mode, groups that guard
  internal data (transcripts, audit or memory), show only to super admins.
- A group an admin keeps out with **Groups not shown in People**
  (`people.unlisted_groups`) shows to nobody, its members included; an admin
  with admin rights active still sees it, marked **Unlisted**.
- A group that is not shown to you is the same "not found" as a group that does
  not exist, so its name is not revealed.

The members of a group leave out people of `people.hidden_groups` and
deactivated accounts, and the member counts leave them out too. A person in an
unlisted group stays listed in People; only the group is hidden.

Groups here only show who belongs where. They grant nothing: access to data,
agents and apps is still managed under **Admin → Access**.

## Finding someone

The search box takes any words: a name, a title, a unit, or something a person
answers for. Case and accents do not matter, and every word has to match. When
a word matches a line of someone's Job Description, that person comes first and
the matching line is highlighted on their row.

**Who** in **Display** picks who is listed: the whole company, your own unit, or
a unit you pick with the units below it, and **Include agents** adds the agents
you may run or own to the same list, each with the Agent mark, what it does, and
the person who answers for it. Under **Light up**, **Leads** keeps everyone who
is somebody's manager and **Agents** only the agents you may run or own.

The whole row opens the person's page. Settled rows carry nothing; a row says
**Needs you** only for an agent of yours that is waiting for you, and **Needs
‹first name›** for someone else's.

## A person's page

The header says the title, whether they are away and until when, whom they
report to, how many people report to them, how many agents they run, and how
many people their agents helped in the last ninety days. Below it:

- **Job description**, written by the person, with an ⓘ that explains it and **Edit job
  description** on your own page: what they do, then **Ask ‹name› about** (on your own page
  **Colleagues can ask you about**) with their Responsibilities, one per row, each with its note
  and how often it comes up as a tag such as **Daily**. Someone who has written nothing reads
  "‹name› has not written a Job Description yet, so there is nothing to ask them about here."
- **Direct reports**: who reports to them; each opens that person's page, and **Show N more**
  opens the rest. Their own manager is in the header and the facts column.
- **Agents**: the agents they run that you may use or own, with the agent's
  one-line job, what it checks with its owner before acting, and, when it sits
  under another agent, which one. Agents only they can use are neither named
  nor counted.
- **Capabilities**: what colleagues have confirmed they helped with.
- **Also owns in {{ brand }}**, when there is something to show: what the records say they own
  that you can see, such as a metric they are the owner of or a knowledge domain they decide
  for. A metric or domain you have no access to is not listed. This is read from those
  records, not edited here.

The list shows what each person answers for and how many agents they run in
their own columns; resting on a face shows their title, unit, manager and
Responsibilities without opening the card. A search for an agent-led unit's
name finds the person who answers for it, and with agents shown, its agents.

The facts column holds their unit, title, manager and email, the backup for their agents,
when the directory last changed them and, in one **Source** line, where those values came
from (an import, an admin edit or the directory sync; "From the hr import" when they share
one source, otherwise per field, including their name when it is not their account's).

**Ask ‹agent›** starts a chat with one of their agents you may run. **Report a
correction**, in the header of every card, sends the admins a wrong manager,
unit or title, or for someone whose account has no name a wrong name, with
the value you think is right; you hear back in your Inbox when they apply or
decline it. A manager is given by email address. Reporting the same thing again
while your first report is still open does not make a second one. You can send
ten reports a day. When a report is about someone who has a manager in the
directory, the manager (including one linked to an {{ brand }} account under another email) gets it first as an Inbox item and can press
**Confirm**; the admins then see "Confirmed by ‹manager›" on the report. The
manager sees your name and the value you propose; only the admins read your
note. You cannot confirm a report you sent yourself. Confirming changes nothing
in the directory, and an admin still applies or declines the report. A card
with no Job Description says so under **Responsibilities**.

The fields of a card say where they come from. **Report a correction** shows
under each field, for example "Title comes from the hr import, imported 2 days
ago", "Title comes from the okta sync, read 12 minutes ago" or "Title comes from
an admin edit", so you can tell whether to correct it here or in the system the
directory is imported from.

## Your Job Description

Open your own card and choose **Edit job description**. The text is yours to
write: your role, what you own, what people should contact you about and what
you do not handle. Add **Responsibility** lines, one per thing you answer for,
with a short note and how often it comes up; search uses them to find you. Up
to twenty lines of a hundred and twenty characters each.

The same dialog has **Show how many people my agents helped**. Turn it off and
your card shows no count; the records themselves are unaffected.

## An agent's place

Every agent sits under the person who answers for it, its owner, and that
person is named wherever the agent appears. An agent has an owner and a
**Backup**, never a manager, and nobody reports to an agent.

An owner can give an agent a place beyond the default:

- **Under another agent** of the same owner. The agent then follows that
  agent's unit, and escalation from it runs through the agent above.
- **A unit** below the owner's own, for an agent that works for one team of
  theirs. An owner places an agent only in their own unit or a unit below it,
  so an agent, and a unit it leads, always sits under the person who answers
  for it; an admin can place an agent in any unit while their admin rights
  are not paused, from the agent's own page (a change an agent makes in chat is
  checked as an owner's). Placing it moves neither
  accountability nor access: the owner still answers for it, and the unit's
  people can use it only if the owner also shares it with their group.
- **A backup**: a colleague who answers for it when the owner cannot (one of
  the agent's contacts where agents can ask their contacts questions), and
  who is offered first when the owner leaves. When the backup's account is
  deactivated they stop being the backup of every agent, and the agent's page
  shows **No backup** until the owner names another.

You set these in two ways. On the agent's page, the **Where it belongs** section lists
Unit ("Owner's unit · Controlling", or "… · follows ‹agent›" when it sits under
another agent), Accountable person, Backup, Under, who answers for it, and the
agents under it; as the owner you see **Change** next to Unit, Backup and Under,
each change is applied at once and the toast offers **Undo**. The backup must
already be one of the agent's Agent Contacts, and Under lists only your other
ready agents. Or you ask your agent in chat ("put the refund monitor under the
controlling agent and make Petra its backup"); that change is applied at once
with Undo, like every other change to an agent's settings, and a change asked
from a scheduled run or by another agent waits for you to confirm it.

### What an agent answers for

An agent has **Responsibilities**: up to ten lines, each up to 300 characters,
of what it answers for ("Answers refund questions"). It has no Job
Description; its description stays the prose it already was. On the agent's
page, the **Responsibilities** section lists them under Place. As the owner you
add, edit, remove and reorder them (drag a row, press Alt and the arrow keys on
its handle, or use **Move up** and **Move down** in its menu), each change is
applied at once and the toast offers **Undo**. Everyone else who can see the
agent reads the list. People search finds an agent by a Responsibility and shows
the line that matched.

An agent proposes its own only while agent conversations and agent chat setup
are on (an admin switches them on in [Instance settings](/admin/server-config)),
because you confirm a proposal as a setting change on a card in your
conversation with the agent. Without them the agent cannot propose, and you write
its Responsibilities and Capabilities yourself on the agent's page; the page
says so in a short hint. From a scheduled run, or from a chat of someone the
agent is shared with, it calls `agent_responsibilities_propose` with the full
list it wants, and `capability_propose` for one Capability. The owner gets a card
in their conversation with the agent, with the agent's reason, and nothing
changes until they apply it; a proposal waits 24 hours, an agent has at most
five waiting, and an applied one has **Undo**. In the owner's own live chat with
the agent the same call is applied at once, and the line still reads as the
agent's, because the agent made the call. An applied Responsibility the agent
proposed reads "Proposed by the agent, approved by ‹owner›", and **Undo** brings
a removed line back with that mark. If you reword a line the agent proposed,
the new wording reads as yours. An applied
Capability shows as declared on the agent's card, not yet confirmed by anyone.
You can also ask your agent in chat to change them (`agent_settings_update`
takes `responsibilities` and `capabilities`).

Escalation from an agent goes to its owner, then to the backup, then to the
owner's manager from the directory. A backup or manager whose account is
deactivated is left out. A deactivated person who is still in the directory
keeps their name in People search, marked **No longer active**: their card, row
and place in the reporting lines stay, but their Responsibilities and
Capabilities are gone. A person whose identity provider stopped reporting them
shows **Not reported by ‹provider› since ‹date›** in the same places (and
nothing else changes about them) until the provider reports them again. The CLI
prints the same words and `--json` and MCP carry the `status` field.

## Agent-led units

An agent can lead a unit of agents: a Refunds desk, say, with the agents that
do refunds under it. The unit sits under the lead agent's own unit in the Unit
filter and in the chart, marked **Agent-led**, and shows the lead agent and the person who
answers for it. When the lead is an agent you cannot see (not shared with you,
or still a draft), you do not see the unit at all, in the Who menu, the chart or
search, nor the agents under it; its owner, the people the lead is shared with
and admins see it. Its members are the agents under its lead, and only agents: a
person is never a member, so nobody reports to an agent. It counts toward its
parent unit's agents, not its people.

To start one, ask the agent in chat ("let the refund monitor lead a unit called
Refunds desk"), or set **Leads unit** in the agent's Place section. A new name
renames the unit; clearing it removes the unit and leaves the agents where they
were, under the agent. The Personal agent cannot lead a unit, and two units in
the same unit cannot share a name, nor can a unit and the unit it sits in. An agent leads a unit only when the
directory places its owner in a unit, so a unit always sits under the person
who answers for it; an admin can make any agent lead one.

To add an agent, put it under the lead. A unit led by an agent cannot be picked
for an agent directly. When an agent joins, the lead is told in its own
conversation with its owner. Every change offers **Undo**.

Leading a unit moves neither access nor accountability: the owner of the lead
answers for the unit, and each member keeps its own owner.

## Help Records

At the end of a run or a chat in which an agent did something concrete for the
person it works for, it can record one line saying so. That person gets an
Inbox item, **Did ‹agent› help you?**, with the line the agent wrote and the
buttons **Yes**, **Not really** and a hide mark. Work someone did for you that
{{ brand }} noticed on its own asks the same question in the same words, so there is
one kind of "did it help" item.

- **Yes** confirms it. The agent owner's card then counts you among the people
  their agents helped, for ninety days. The line itself is seen only by the two
  of you.
- **Not really** keeps the record between the two of you and counts nothing.
- Hiding it removes it from both of you.

After you decide, the item says what others now see: "…card now counts you
among the people their agents helped. Only the two of you see this line.",
"Nothing is counted." or "Hidden from both of you."

An agent may record at most three Help Records in one session, never for its
own owner, and never by quoting the conversation: it says in its own words what
it did.

Help Records come with the **People section**, which an admin switches on in
[Instance settings](/admin/server-config). While it is off, agents cannot
record help and cards show no helped count.

## Capabilities

A **Capability** is one kind of work a person or an agent can be asked for,
declared by its holder and confirmed by the people who received that work. A
person's page lists them as **Confirmed by N people**, **Declared, not yet
confirmed by anyone** or **Stale**. The holder's own agreement is separate from
that: a Capability can be agreed by its holder and still be confirmed by nobody.

On your own page choose **Declare a capability**, give it a name and a line on
what it covers, and **Edit** or **Retire** it later from its menu. An agent's
owner does the same on the agent's page. The command line does the same with
`agnes capabilities`.

When someone received work from a person or an agent that declared a
Capability, {{ brand }} asks them in their Inbox: **Did ‹name› help you?** **Yes**
confirms it, **Not really** closes the question, and **This is about…** picks
which of the holder's Capabilities the work was. You are asked only about
people and agents who declared something, at most two questions every six
hours, and never twice about the same piece of work.

The work that counts is what {{ brand }} already records: a Help Record you
confirmed, an artifact you read that someone else made, an Agent Question
someone answered for you, a delegation it served,
memory someone taught, a certification someone resolved, and a thumbs-up on an
agent's answer. {{ brand }} never reads a conversation to find them; it looks only at
who did what, and when.

When people have confirmed help that fits no declared Capability, the holder
gets a proposal on their page: **People confirmed you helped with ‹topic›**,
with **Add**, **Rename** and **Dismiss**. A dismissed proposal comes back only
once twice the evidence has come in.

A Capability with no new confirmation for 180 days becomes **Stale**, and one
stale for twice as long is retired.

Who sees what: a person's Capabilities, everyone signed in; an agent's,
whoever may run that agent; which piece of work confirmed it, only the person
who received it; proposals and dismissed ones, only the holder; admins see
counts only.

"Who can help with…" is `agnes directory capabilities "refunds"` or the MCP
tool `find_capability`, confirmed Capabilities first. People search ranks a
confirmed Capability above a Responsibility line. Capabilities grant nothing
and change no delegation.

Capabilities come with the **People section**, which an admin switches on in
[Instance settings](/admin/server-config). An agent proposes its own only while
agent conversations and agent chat setup are on.

## From the command line and MCP

The same lookups are commands and tools, so a script or an agent answers "who
should I ask about this" from them:

```bash
agnes directory search "refunds"
agnes directory units
agnes directory unit "Finance / Treasury"
agnes directory search --view coverage
agnes directory search --view away
agnes directory search --view away --from 2026-12-21 --to 2027-01-03
agnes directory reporting-lines --highlight operations
agnes directory person someone@example.com
agnes directory groups
agnes directory group "Finance"
agnes directory reporting-lines --access-group ID
agnes directory route "refunds"
agnes directory resolve "lead:Finance / Controlling"
agnes directory changes --since 7d
agnes directory job-description show
agnes directory job-description set --file my-job.md
agnes directory correction someone@example.com --field manager --proposed lead@example.com
agnes directory correction-confirm REPORT_ID
agnes help-records list
agnes help-records decide RECORD_ID confirm
agnes directory capabilities "refunds"
agnes capabilities declare "Refund disputes"
agnes capabilities confirm KEY
```

With `--from` and `--to` (both, at most 366 days apart), the search lists each person's absences in
that range, and `--view away` keeps the people away at any time in it, so an agent planning on-call or
a holiday cover sees who is out on which days, including a half day at either end. A person shows at
most 50 absences in a range, earliest first; when there are more the search says so, and a shorter
range shows the rest. Without the range,
`--view away` lists who is away today. A server older than this release would ignore the range, so the
CLI refuses it there. The MCP tool `directory_search` takes the same range as `away_from` and `away_to`. The
chat uses the same search: ask it who is away next week.

The MCP tools are `directory_search`, `directory_units`, `directory_route`, `directory_person`,
`directory_unit` (pass the unit's name or path as `unit`), `directory_groups`, `directory_group` (the group's id only; find it with `directory_groups`), `directory_reporting_lines` (also takes `access_group`), `directory_resolve`, `directory_changes`, `directory_job_description`, `directory_job_description_set`,
`directory_correction_report`, `directory_correction_confirm`, `record_help`, `help_records_list`,
`help_record_decide`, `find_capability`, `capabilities_list`,
`capability_declare` and `capability_confirm`; an agent run also has
`agent_responsibilities_propose` and `capability_propose`. Use `directory_search` to look
someone up by name, title or unit, or to find who answers for an area, and
`find_capability` to find who can be asked for a kind of work. Admins also have
`admin_directory_corrections`, `admin_directory_correction_decide` and
`admin_directory_orphans`, which do what Review and the orphaned agents list do
here, and decide a report only when the admin tells the agent to. An agent reads the directory as the person it runs for,
so it sees exactly what that person would see here.

## Asking who handles something

Ask {{ brand }}, or any agent you work with, "who handles refunds?" or
"who can take the Stripe reconciliation now?". The agent calls the route, which
matches your words against everyone's Responsibilities the way Find a person
ranks them, and answers with:

- **Who answers for it and why**: the active person whose Responsibility
  matched best, the line that matched, and that it comes from their own Job
  Description.
- **What can do it now**: a ready agent you may run, with the person accountable
  for it. Nothing is named when no agent you may run fits.
- **The backup**: who gets a question when the owner does not answer within the
  handover time (4 working hours unless an admin changed it).
- **Who is above them**: up to three people up the manager line, active accounts
  only; members of the groups an admin keeps out of People are never named.

When nothing matches, the agent says it does not know and may name people whose
title or unit matched. The route describes the organization and grants nothing.
Your agent also knows whom it works for: your card lists the people who share
your manager, so it can tell who your colleagues are.

From the command line: `agnes directory route "refunds"` (add `--json` for a
script).

## Asking who holds a role

Ask "who is the head of Controlling" or "who is Anna's manager". The agent resolves a
role address and names the person it points at today:

- `lead:Finance / Controlling`: the person placed in that unit who reports to
  someone outside it. When several tie, the agent names them and asks which you mean.
- `manager:anna@example.com`: that person's manager in the directory.
- `responsible:refunds`: whom the route says answers for the topic.

The answer says why that person and since when, which is when the directory row
behind it was last written, not a hire or promotion date. When nobody active
holds the role the agent says so instead of guessing. Members of the groups an
admin keeps out of People are never named. From the command line:
`agnes directory resolve "lead:Finance / Controlling"`.

## What changed in the organization

Ask "what changed this week". The agent lists who joined, left, moved unit or
changed manager or title, newest first, with the old and the new value. Admins
also see the agents whose owner was deactivated in the period. The list begins
when this record was introduced, so earlier changes are not in it. From the
command line: `agnes directory changes --since 7d` (a date or `7d`, `2w`, `12h`).
A long period is read a page at a time: when older changes remain the list says so and gives a
`--cursor` for the next page. A manager in a group the People settings keep out of the listing shows as
nobody, and a name is the account's first, then the directory's.

## For admins: corrections and orphaned agents

The import of the directory and how to keep it current are in
[Admin guide: the directory](/documentation/admin-directory). Directory sync can
fill managers, titles and units from your identity provider: see
[Directory sync](/documentation/admin-directory#directory-sync) there. [Admin → Directory](/admin/directory) lists the
directory sources in their order (admin edits first, then imports in source order,
then directory sync), each with how many people it knows and when it was
last updated, and a provider that is not connected yet with **Connect**. Under
them, **Settings** shows who is left out of People and whether help counts show
on cards, with **Change** to Admin → Settings → Privacy. At the top it shows the
two things that need an admin:

- **N correction reports · Review.** Review shows the reports a hundred at a
  time, with how many of all of them are shown and **Show more reports**, each with the current
  value and where it came from ("from the hr import", "an admin edit"), the
  proposed value, the reporter and their note. **Apply** writes the value as an
  admin edit of that one field for that one person, which a later import or
  sync never overwrites and which stays until an admin releases it. Their other
  fields keep their source and keep updating, and when the import that supplied
  the person no longer lists them, the edit keeps them in the directory. **Decline** closes the report. The reporter hears back in their Inbox
  either way. A report about "other" cannot be applied: change it in the source
  and decline the report.
- **N agents have no active accountable person · Transfer.** When a person's account is
  deactivated, their agents are listed, each with a choice of "Backup · ‹name›"
  or "Manager · ‹name›", only while that person's account is active; a person's
  own Default agent is never listed. **Transfer** moves each agent on its own:
  it keeps its configuration, schedules, memories and the groups it is shared
  with, its run history moves to the new owner, and from then on it reaches
  only what the new owner can; its live agent tokens are revoked and its
  webhooks removed. An agent whose transfer fails stays in the list with the
  reason, and one with no candidate links to Admin → Agents. When super admin
  mode is on, only a super admin can transfer.

  The agents that sat under a transferred agent are detached from it: they stay
  with their owner, keep their own unit and sit directly under their owner from
  then on, because an agent never sits under another person's agent. For the
  same reason the transferred agent no longer sits under the agent it sat
  under. It takes its place from the new owner: it sits in the new owner's
  unit, no longer leads an agent-led unit, and has no backup until the new
  owner names one. A transfer that fails changes none of this.

  When an agent is deleted, the agents that sat under it move up to the agent
  it sat under, or, when it sat under none, sit directly under their owner in
  the unit it was placed in. An agent-led unit it led is removed.

Two settings in [Instance settings](/admin/server-config) shape what everyone
sees:

- **Show helped counts on cards** (`capabilities.help_counts`, on by default).
  Turn it off and no card shows how many people someone helped; the Help
  Records themselves stay.
- **Evidence before a Capability is proposed** (`capabilities.propose_after`,
  3 by default): how many confirmed pieces of work on one topic make a proposal.
- **Days before a Capability goes stale** (`capabilities.stale_after_days`, 180
  by default): days without a new confirmation before a Capability is stale.
- **Groups left out of the People section** (`people.hidden_groups`, empty by
  default). Members of these groups, external guests for example, are not
  listed, not counted in the units and not found by anyone else. Their own card
  tells them they are left out. The people who report to a hidden person still
  see them as their manager on their own card.
- **Groups not shown in People** (`people.unlisted_groups`, empty by default).
  Group ids or exact Group Keys. The difference from the setting above: that
  one hides the members of a group, this one hides the group itself, and its
  members stay listed. An admin with admin rights active still sees such a
  group, marked Unlisted.

People is switched on by an admin under **People section** in
[Instance settings](/admin/server-config); it needs the Postgres app-state
backend. That one switch also covers the directory, Capabilities, Help Records
and directory sync.
