### Added
- Home in one column behind the `home_focus_layout` rollout switch: the date, greeting and ask box, then what needs you, then your numbers and artifacts. Customize reorders or hides those two.
- One-column Home: numbers that need attention come first, and Done for you lists what your agents finished this week with each run's outcome.
- One-column Home opens with a short brief under the greeting: which numbers need attention, how many other things need you and the next meeting, each linked to its section, with when Agnes last checked your numbers.
- One-column Home splits what waits on you into **Needs you**, **Coming up** and **For your information**. Access requests, decisions to confirm, agent questions and failed tasks act right on the row with Undo; decisions, reports and other items open in a panel on Home instead of the Inbox.
- A number's tile shows how close it is to its target when its data has one, and the number's panel draws its recent history with the range of the earlier periods and the target line. A number that needs attention offers **Draft a message** to ask the people behind it; the message opens in chat and goes out on Slack only after you approve it.

- One-column Home follows the order of a briefing: **Where you stand** (Agnes's summary of your numbers with counts on and below target), the ask box, **Done for you** as agent cards, your numbers, then what needs you. Number tiles show **On target** or **Below target**, a red edge when they need attention, and open their panel when selected. A number that needs attention shows its severity and suggested next step in Needs you, with **Draft a message** and **Not a problem** on the row.
- The agent that checks monitored numbers now writes a suggested next step for each number that needs attention, and a two-to-four-sentence summary that names what changed, against target or the previous period, and the likely cause.

### Fixed
- Home: a monitored number shows one quiet line under its value, with **Needs attention** when its latest check found something, instead of a set name, a repeated snapshot and an "Unpin and stop tracking this pin" link on every tile. Monitored numbers are removed from their tile menu like any other pin.
- Home: a number whose monitoring set sits on a later page no longer claims its monitoring setup is pending, and opening a monitored number opens its open finding rather than a resolved one.
- Home: the panel for a monitored number leads with what Agnes found and the actions that matter (Mark as seen, Remind me tomorrow, Ask in chat), then the number at that check with its approval. Check now and unpinning move to the panel's menu, and a number Agnes hasn't checked says so instead of showing another number's summary.
