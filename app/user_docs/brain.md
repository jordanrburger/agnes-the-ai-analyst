---
title: Brain
summary: Where {{ brand }} keeps what it knows about your business, grouped into topics, and how you review what waits on you.
section: Working with data
order: 31
requires: knowledge
---

**Brain** is one place for what {{ brand }} knows about your business: the definitions of your metrics and terms, the [company decisions](/documentation/company-decisions) people recorded, and what agents learned and people reviewed. Open it from [Brain](/knowledge) in the menu. It opens on Needs review when something waits on you, and on Topics otherwise.

## Topics

A **topic** is one business idea, such as ARR or Churn. Its page gathers the agreed definition, the decisions that apply, what was learned, ready answers and the data behind it, and shows where two items disagree. Topics are grouped by **subject**, such as Finance or Sales. You only see the items you may read.

## What agents follow first

When sources disagree, agents follow decisions first, then definitions, then what was learned, then documents.

## Needs review

**Needs review** lists what only you can settle: items that disagree, decisions recorded in your name, open questions you can answer, definitions you own that need a look, and learned items to approve. Package usage is shown on definition views; it is not needed to open Needs review.

## Proposals and their checks

When an admin turns on **Show check results on Brain › Company memory**, each proposal waiting on the Company memory page shows what its checks found, in the same words as Review: **Verified**, **No clear gain**, **Failed**, **Queued**, **Checking** or **Couldn't check** with the reason. You can approve a verified proposal right there. A proposal whose checks did not pass or have not run yet offers **Open in Review**, where you can edit and re-check it, and **Reject**; if you can't open Review, you can still reject it. **Needs review** then counts every proposal waiting on you, once each, so its count matches the Company memory page.

With the setting on, an item in use reads **Verified** when its checks passed, and **Applied without checks** when it was approved before its checks passed or could run.

## When Agnes approves on its own

Your admin can let {{ brand }} keep company memory up to date on its own. Then a correction or a fact someone teaches in a conversation is stored for everyone within minutes, with no review queue: {{ brand }} reads the person's own words and approves or rejects the change itself. A proposal shows **Approved by Agnes** or **Rejected by Agnes** with the reason, and Admin › Improvement reads as a log of those decisions. It says no to anything that is not lasting company knowledge, is not backed by what the person actually said, only matters for one task, is sensitive, or looks planted. Memory checks and domain choices are not used. People still decide when new knowledge contradicts what is stored, when it touches an agreed metric or glossary term, or when it would reach more people than an item does now.

## Who an item applies to

Each learned item says who it applies to: the whole company or one group. With **Show check results on Brain › Company memory** on, the column is called **Reaches**, the same word Review uses. Notes {{ brand }} keeps only for you are in Settings › My memory, not in Brain.

## The map

**Map** shows the people, clients, projects and other things found in your documents, and how they connect: the same map as in the Library. Click a dot to open it right on the map, with its connections and the documents that mention it, and move from one dot to the next without leaving the map. Click a type in the legend to hide it, or double-click it to show only that type.

## Brain pages

{{ brand }} can also write what it knows as pages you read like a colleague's notes. Open **Brain** in the menu and you land in Artifacts, filtered to Brain. A **Brain** is the company as a whole or one memory domain that has been shared with groups. You see one **Brain Space** for each Brain you may read: **Brain · Company** holds what reaches everyone, and a space such as **Brain · Finance** holds what reaches the people who receive the Finance domain. A fact meant for two domains shows on a page in both. Losing access to a domain closes its pages at once. Each space lists its pages grouped by topic area. A page is about one subject, such as MRR. It starts with a short "In short", then explains the subject in plain sentences. Tables, data sources, skills and artifacts it mentions are links when {{ brand }} finds them. Where two people say different things, the page says so and who said what. A page is written in the language its items are written in, from at least three items (or fewer when one is a whole procedure); otherwise a subject is folded into a broader page. The page owner is **Agnes Brain**, and Brain pages are listed only under the Brain menu and in search under the **Brain** group, not among your other artifacts. They are plain Markdown pages. Nobody edits a page by hand, admins included; a comment is the way to change it.

**See where a sentence comes from.** A small dot in the margin sits next to each sentence. Click it to open a card with who said it and when. Their own words show only to Domain Owners of the item's domain and admins, and the link to the conversation opens only for people who may read it. The card shows only what a session of yours would receive.

**Fix a page.** Select a sentence or the page and add a comment, or choose **Suggest text** and write the wording you think is right. You do not choose what kind of comment it is: {{ brand }} reads it and decides whether it corrects what the page says, adds something new, asks to arrange pages differently, or needs nothing. It answers in the comment thread, and the thread is marked addressed or dismissed. Where changes are applied automatically the answer comes within minutes; where changes wait for review, it comes after a Domain Owner or admin decides. If your comment changes the answer, the page is rewritten, and the earlier wording stays in its versions. You can comment only a limited number of times a day; {{ brand }} tells you in the thread when you reach it.

**Approve changes.** Where changes wait for a person, Domain Owners of the domain and admins see a **Suggested changes** panel beside a page, with the current and suggested text and what the checks found. **Accept** applies it, **Reject** closes it, and the person who commented gets {{ brand }}'s reply. People who cannot decide a change see no panel. Changes that do not fit one sentence stay on the Review page.

**With Brain autopilot.** When an admin turns on the `brain_autopilot` switch, there is one Brain Space for the whole company, **Brain · Company**, and every company fact is written onto its pages, old and new. Memory domains no longer decide who sees a page; they only help group facts by subject. Facts kept for one group, one person or one agent, and facts from a source not everyone may open, stay off the pages. When someone says something that contradicts a fact on a page, the page says who says what, and {{ brand }} comments on that sentence with both versions, tagging the people behind each side and the owner of the metric it names. Each of them also gets a decision card in Agnes when a conversation of theirs is about it; until then the tagged comment is how they hear of it, and admins see it on Decision requests. Once it is settled, {{ brand }} answers in the same comment thread and the page is rewritten.

**What the Brain learned.** When an admin turns on the `brain_learned_page` switch, a Brain page or Brain Space offers **What the Brain learned** in its menu (`/brain/learned`), a page that tells the Brain's week as a story. At the top it says in one sentence what Agnes learned, corrected and dropped this week and from how many people, with a chart of the last two weeks, the change from the week before, and an (i) on each number that says what it counts. **Contradictions** come next, most people first: a stored fact and a newer statement side by side, who said each, and how often the current fact was used in answers this week, with **Settle it** for people who may decide it. Admins also get **Improvements**: how many questions several people asked that the Brain could not answer (the ones the business is usually wrestling with), how many one person asked, and how many facts point at data the Brain cannot reach, each linking to Admin › Improvement, with the questions several people asked listed. **Settled this week**, **Where the Brain grew** and **Who taught it** follow, then **Every change**, 25 at a time: learned, corrected, removed or contradiction settled, with what a fact used to say, the Brain page, the conversation (when you may open it) and the reason. If you may retire company memory, a learned or corrected fact has **Undo**. Admins also get **What Agnes refused**. You see only the facts your own conversations would receive, and a sensitive conversation is never linked.

**How Agnes settles things on its own (Brain autopilot).** One fact can have several competing versions, for example a CCTV rule stored as 14 days while people say 30 or 90. When one person disagrees, nothing changes until people settle it. When more people independently say one version (at least two, more than stood behind the stored fact, and more than any other version), Agnes applies it, closes the other versions and gives the counts as its reason. Once a person has settled a fact, Agnes leaves it to people from then on. Agnes also closes an open question once a stored fact answers it, and says which fact.

An admin can ask {{ brand }} to re-read a sample of pages against the memory behind them with a stronger model; it rewrites any page with problems. An admin turns Brain pages on in server configuration with the `brain_pages` switch; they also need corporate memory and the `artifact_knowledge_spaces`, `artifact_space_reader` and `artifact_viewer` switches. While the switch is off, the Brain menu opens Brain as before and the pages cannot be opened.

**What a conversation gets from Brain pages.** With the **Brain autopilot** switch on, a new conversation gets the list of every Brain page you may read, each with its title, link and "In short" lines, instead of a ranked list of single facts. At your first question {{ brand }} also loads the one page that best matches it, in full, and it opens any other page by its title when a topic comes up. You can read a page yourself with `agnes memory page "<title>"`. Company facts then reach everyone in the company, whatever their memory domain; facts kept for one group, one person or one agent keep their limits, and so do facts learned from a source you may not open. When two people disagree about a fact, conversations get it with a note such as "Disputed: Jana says ARR includes implementation fees on multi-year deals. Being decided." Turned off, conversations get the ranked facts as before.
