---
title: Your computer
summary: A persistent machine of your own, with files, a browser and Docker, where your agents do their work and where you can watch them.
section: Building with {{ brand }}
order: 45
requires: computers
---

## What a computer is

A Computer is a machine that belongs to you and stays yours between conversations. It has its own files, a desktop with a browser, and Docker, so an agent can install a tool, start a database or keep a long job running and find it again the next day. Agents have administrator rights (`sudo`) on the computer itself and nowhere else, so they can install system packages; packages installed that way stay until you **Reset** the computer, which keeps your files but starts the system fresh. {{ brand }} keeps your files and logins on the computer's own disk, so they survive sleep and Reset.

Open [Computers](/computers) to see yours. You find it in your **Settings**, under **Computers**; it also opens from **Full page** in the **Computer** pane beside a conversation. Nothing runs there until it is started, and a computer that nobody uses goes to sleep on its own after about an hour.

## Your first computer

The first time you open [Computers](/computers), {{ brand }} creates **My computer** for you. It starts out **Asleep**, which means it costs nothing and holds only your files. Choose **Start**: the first start takes up to a minute or two, the page shows **Starting**, then **Running**. When the computer does not come up the page shows **Failed** with a **Start** button to try again; if the host that runs computers cannot be reached, it says so and offers **Try again**.

Where an admin has limited how many computers can run at once, **Start** says so when every slot is taken; try again later or ask the person who runs your instance.

## Watching the screen

A running computer shows its screen on the page, the same desktop the agent sees: its browser, its terminal, whatever it has open. The screen is view-only, so scrolling or clicking over it does nothing, until you **Take control**. While nothing is open, the screen shows a background with the computer's name, and a bar at the bottom of your own screen lists the open windows beside a clock (in UTC). When your computer has a browser, the bar starts with **Browser** and **Terminal**: after you **Take control**, **Browser** opens your browser again if you closed it, and **Terminal** opens a command line on the computer, signed in as the computer's own user, not as an administrator; a computer created before these were added shows a black screen, or the bar without the two buttons, until you **Reset** it. A line beside it says who is driving. The button with two arrows pointing apart, above the screen, makes it fill the browser window, which helps when you work on it yourself; the same button, now with the arrows pointing together, brings the page back. You see it only from your own signed-in browser session, and nobody else sees your computer's screen. Right after a start the page keeps showing **Starting** until the desktop answers, which can take a little longer than the computer itself; if it has not appeared after about two minutes the page says so and offers **Try again**.

## The computer in the conversation

A conversation that runs on a computer, in Chats and in an agent's conversation on the Agents page, has **Computer** at the top. It opens the computer's live screen beside the conversation, with **Take control** and **Hand back**, so you watch the agent work without leaving the chat. It opens by itself when the agent starts using the browser, unless you closed it in this conversation; unsaved edits to an app's code open beside the conversation are saved to its draft first. On a phone, where the screen covers the conversation, Back closes it, and it steps aside while the agent waits for your OK or your answer, and comes back once you have answered; open it during that wait and it says **Waiting for your answer**, with **Back to the conversation**. While the computer wakes up for your message, the conversation says **Starting your computer…** instead of thinking.

Where the agent panel beside a conversation has an **About** tab, it shows **Computer**. **Open** there opens the same **Computer** pane beside the conversation: the computer's name and state, **Take control** or **Hand back**, a line about who is driving, and the sites its browser may open. **Full page** opens the computer's page, which has **Back to the conversation** to return. Start and Hibernate are on the panel and on the computer's page, and when one is refused the message says why: an agent is working on the computer (wait for its turn to finish, or stop it in the conversation), or no room on the host for another one. The panel's **Runs on** also has **+ New computer for this agent**.

## The browser

Your agents can use a browser on the computer: you see it on the screen while they work. It keeps its sign-ins, so a site you or the agent signed into stays signed in for the next conversation. Opening and reading pages happens without asking; clicking, typing and sending may ask you first, the same way other actions do. One conversation at a time uses the browser.

The agent does the task itself and asks for your hands only for the one step it cannot do: a captcha it could not pass, a code sent to your phone, a sign-in or card details. You get it in your Inbox under **Needs you** and on your iPhone, and in the conversation as a card, **<agent> needs your hand**, with that step and the agent's live screen on the page it stopped at. **Take control** on the card makes that screen yours right there in the conversation: do the step, then **Hand back** on the same card, and the agent carries on with the rest of the task from that page. Once handed back, the card folds into one line. The agent's browser stays open on that page for half an hour while it waits. If you come back later and its browser has closed meanwhile, the card says so instead of showing the screen, and **Ask <agent> to open it again** has the agent open the page again; a new card with the live screen follows. On the computer's page, a request shows as **I need your hand**, with **Take control** and **Not now**; **Not now** leaves it as "Not now · waiting for your hand" until you come back. **Take control** is on every computer with a browser, your own and each agent's, whether or not an agent has asked; a sleeping computer says to start it first. Open the computer and **Take control**: you get the screen you are looking at, so beside an agent's conversation it is that agent's screen and on **Your screen** it is your own, and that agent's browser waits while you work on it. When you are done, **Hand back**: the agent whose screen you took gets your message and carries on where it stopped, whether or not it asked. From the command line: `agnes computer take-control <computer>`, and `agnes computer hand-back <computer> --note "Signed in"` to add a note for the agent. Listing and reading a computer from the command line works right after `agnes auth login`, and shows the computers you already have: your first computer is created when you open **Computers** in the web app, not by listing from the command line; commands that start, stop or change a computer need a full-surface token, which you create under **Settings → API** and load with `agnes auth import-token`.

To limit which sites the browser may open, list them: `agnes computer sites <computer> example.com app.example.com`. Other sites are refused. `agnes computer sites <computer>` shows the list and `--clear` allows any site again. A change applies to conversations that start afterwards. The computer's page lists them under **Allowed sites**, where you can add and remove them too. With saved logins on, the browser can also reach {{ brand }} itself, which its sign-in helper talks to. This limits the browser only, not the agent's other tools: the shell and Docker in the computer reach the internet through the host, and the sandbox's list of allowed hosts for commands does not apply inside a computer.

Where your administrator has turned on links for refused sites, an agent whose browser is refused a site that is not on the list tells you which site it was and gives you a link. The link opens the computer in [Computers](/computers) with **Add an allowed site** filled in with that site; check that it is a site you want the browser to open and choose **Add site**. Nothing is added until you do, and agents still cannot change the list themselves. A site you add applies to conversations that start afterwards, so start a new conversation and ask again.

If the computer was made from an out-of-date image, it has no browser: the computer's page and the agent panel say **This computer has no browser**, and the agent is told it has none. {{ brand }} builds a new image on the host; once it is ready, restart the computer (**Reset** keeps your files and logins).

## Saved logins

You can save a login for a site on the computer so your agents can sign in to it without the password appearing in the conversation or in their tools. Save one with `agnes computer login add <computer> --origin example.com --username you@example.com`; the password (at least 4 characters) is asked for without being shown, and goes to {{ brand }}'s vault. `agnes computer logins <computer>` lists them (site, label and username, never a password) and `agnes computer login remove <computer> <login>` deletes one. Saved logins belong to the computer, so every agent working on it can ask for them; an agent working on another of your computers cannot.

When an agent needs to sign in, it opens the site's sign-in page and asks for the saved login to be filled. You are asked to approve first, as for other actions. A small helper in the computer's browser then types the username and password into the page, only when the page belongs to the site you saved the login for and the computer's allowed sites include it. The agent is told which fields were filled, not the values, and a saved password is hidden if it shows up in the conversation. The agent then clicks the page's sign-in button itself.

Agents are administrators on their computer, so an agent that sets out to read a saved password or a stored session on its computer can. Save logins, and sign in on your screen, only for sites you would let that computer's agents use on your behalf.

Some sign-ins need you: Google, a code sent to your phone, a captcha. Sign in yourself on the computer's screen on this page; the browser keeps the session. To check the helper is working, start a conversation on the computer and run `agnes computer logins <computer> --check`.

## A screen for each agent

When several of your agents work on one computer, each gets a screen and a browser profile of its own, so one agent's browser no longer waits for another's. On the computer's page, **Your screen** is the desktop you work on, and one more entry appears for every agent that has a browser open: choose it to watch that agent. Beside a conversation, the **Computer** pane shows only the screen of that conversation's agent, and says so until the agent opens its browser; **Take control** there takes that screen. An agent keeps its own browser between conversations, with its own sign-ins.

The sites you sign in to on **Your screen** reach your agents. **Take control** opens a browser on your screen; sign in to what you need, then **Hand back**. {{ brand }} copies the cookies and local storage of the sites you visited into a login store for the computer, and each agent's browser starts with them, so an agent does not sign in again; an agent that is already working has them within about half a minute. If you limited the sites the browser may open, only those sites are copied. The store keeps no password you typed, but it does keep the session of a site, so treat it like your logins. {{ brand }} never shows its values to anyone, you included: `agnes computer login-store <computer>` lists the sites and counts, and `--clear` deletes it.

**Take control** holds only your own screen: agents working on their own screens keep going. The exception is a hand request: when you take control from an agent's **I need your hand**, you get that agent's screen and browser instead of your own, with the line "You have control of <agent>'s screen"; its browser waits, you work on the page it was on, and after **Hand back** it carries on from there. A sign-in you make on the agent's screen stays with that agent; to save a sign-in for every agent on the computer, take control of your own screen instead. If that agent's browser has been closed meanwhile, you get your own screen as usual. `agnes computer screens <computer>` lists the screens that are open.

## Files

**Files** lists the folders of a running computer. Switch between **Home**, the agent's home folder, and **Work**, its work folder; you can browse the folders inside them from the page but not go above them, and the agent reads and writes them in its conversations. Your {{ brand }} workspace folder is shared into the computer, so what the agent saves there is the same folder you see elsewhere. While the computer is asleep the list asks you to start it.

## Services

**Services** shows the Docker containers running on the computer, for example a database the agent started. Choose **Stop** on a row to stop one; the page asks first. Services run only while the computer is awake: when it falls asleep, they stop with it.

## Your agents' computers

Your agents share your computer, **My computer**: every agent you own works on it unless you give it another one, and it is created the first time one of them needs it. Your default agent and conversations without an agent use it too. From the command line, `agnes agent computer <agent>` shows the computer an agent works on, `agnes agent computer start <agent>` and `agnes agent computer hibernate <agent>` wake it or put it to sleep, and `agnes agent computer assign <agent> --computer <id>` (or `--own`, `--none`) chooses it.

## More computers and assigning agents

By default you have one computer. Your admin can let you have more, for example so that an agent that reaches sensitive sign-ins or files works apart from the others. When you are at your limit, **New computer**, **+ New computer for this agent** and asking an agent in a chat to get its own computer are refused with a message that says so; your agents keep sharing the computer you have. If you already had more computers than the limit, you keep them all and they keep working; you just cannot add another.

To give an agent a computer of its own, choose **+ New computer for this agent** in the agent's panel, or `agnes agent computer assign <agent> --own`; it is named after the agent. In a chat you can ask the agent to use another computer of yours, its own, or none; the change is made at once and the chat shows it with **Undo**, like any other change to an agent's settings. With no computer assigned, the agent works on **My computer** again.

To assign agents on the Computers page, open the computer, **Agents**, **Assign…** and pick the agents; an agent's page shows **Runs on** with the computer's name and a link to change it. From the command line: `agnes computer assign <agent> --computer <id>`. You can assign only agents you own, and only to your own computers. Scheduled runs of an assigned agent execute on that computer too.

## Snapshots

Where your admin has turned snapshots on, a computer's page has a **Snapshots** section. **Take a snapshot** saves the computer as it is now; each snapshot is listed newest first with **Restore**. Restoring asks first: the computer and its home folder (its files and the browser's sign-ins) go back to how they were then, and it stays asleep until its next use. Changes made since are lost; your shared files and the logins saved in the vault stay as they are. It is refused while an agent is working on the computer.

## Reset and Remove

**Reset keeps your files and logins.** It rebuilds the machine from the current image, which is how you get a fresh system or a newer image, and keeps everything in your home folder. It is refused while conversations are running on the computer.

A conversation that was running when {{ brand }} itself restarted does not keep the computer busy or hold its memory: {{ brand }} ends what it left running on its own, usually within ten to twenty minutes, and the conversation starts again when you send it the next message. On most installations a reset, hibernate or remove ends it at once; where it does not, try again a few minutes later.

**Remove** deletes the computer and its files. Nothing brings them back, so the page asks you to confirm. When an agent is working on the computer, the dialog stays open and says so; wait for its turn to finish or stop it, then try again. Deleting an agent ends everything it was running on any computer, including your own, and frees its screen. An agent's computer of its own is removed with it; the delete dialog says so. If you remove your default computer, a new empty **My computer** is created the next time you open Computers.

An admin can set the instance to delete computers that stay asleep for a number of days. Only the machine is deleted then; your files are kept and **Start** builds it again.

## When the computer is unavailable

A conversation whose agent works on a computer always runs on that computer. While it waits for the computer, the chat shows **Starting your computer…**. If the computer cannot start, the message is not answered and the chat says why and what to do, for example: "Your computer could not start: the host that runs computers is already running as many as it allows. Try again once one of them has gone to sleep, or ask an admin to raise the limit." Other reasons are a host that cannot be reached, a computer that did not get ready in time, a full disk (delete files you no longer need on the computer, or ask an admin to make room on the host; Reset keeps the home folder, so it frees little), or one that failed to start. Reload the page and send it again once the computer can start; the conversation keeps its history.

## Teach a task

When your admin has turned it on, you can show a computer a task instead of describing it. Open the computer, press **Take control**, then **Teach a task**, and do the task in the browser on the screen. {{ brand }} records the pages you open, what you click and what you type, never a password and never a screenshot. Teach a task works on your own screen, not on an agent's. A recording stops after 15 minutes or 200 steps, or when you hand the computer back.

Press **Stop and save**, give the skill a name, and it appears in your Library as a private draft. It lists the sites it uses and the sites that asked you to sign in; save a login for those on the computer (`agnes computer login add`) so the skill can sign in without a password. Test it with `agnes computer teach test`, which does each step in the computer's browser and tells you which passed or failed, then publish it like any skill. The browser must be open in a conversation for recording and testing to work.

## Kinds

The page's Settings section lists the agents on the computer, how long it may sit idle before it sleeps, and its kind. **Full machine** is a virtual machine with its own kernel, the kind that keeps the computer most separate from the host. **Lightweight** is a system container that shares the host's kernel; it starts faster and Docker works inside it too. Your admin chooses which kind new computers get.
