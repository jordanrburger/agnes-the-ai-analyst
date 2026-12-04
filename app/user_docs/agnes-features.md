---
title: "{{ brand }} features"
summary: Plain-language pages on what {{ brand }} can do, which parts your instance has turned on, and a timeline of what is new since you were last here.
section: Getting started
order: 50
requires: agnes_features
---

## What this is

{{ brand }} features is the product tour inside {{ brand }}. It answers two
questions without sending you to the release notes: what can {{ brand }} do for
me, and what changed while I was away. It is written for business users;
each feature page ends with a part for builders, and one separate article
explains how {{ brand }} is built.

It is a different thing from this user guide. The guide tells you how to do a
task step by step; {{ brand }} features tells you what exists, who decides whether it
is on, and where to start.

## The overview

The [overview](/features) lists every feature area as a card: chat, company
data, metrics, company knowledge, agents, artifacts, data apps, skills and
plugins, your own tools, governance and the experimental agent wallet. A short
table explains which tool to use when: a chat for a question now, an agent for a
recurring job, an artifact for a document people read, a data app for a tool
people click through. It also shows the newest highlights of what is new and
links to the full timeline.

## Feature pages

Each area has its own page, at `/features/<page>`. A page explains why the
feature matters with a short scenario, lists what you can do as capabilities,
shows what it looks like, says who controls it and then, below a divider, goes
into how it works, how to build on it and how to extend it.

Every capability carries two kinds of status:

- **The editorial status**: *Available* (on by default, it may still need a
  prerequisite), *Admin turns on* (off by default; an admin enables it, or your
  operator when the setting is locked) or *Experimental* (off by default and
  still changing).
- **What it means on your instance**, shown where {{ brand }} can tell: *on*,
  *off, ask your admin*, *off, set by your operator* or *not available on this
  instance*, for example because it needs the Postgres app-state backend. A
  capability without this second status shows its editorial status only.

The second status is worked out for you each time you open the page, so it
follows what your admins change. It never shows settings, hosts or secrets.

## What is new

The [timeline](/features/whats-new) lists the business-relevant changes
since the start of the edition, newest first. By default it shows the last 30
days. Pick another period, narrow it by feature area, search it, show only
highlights, or include changes meant for admins. Each entry links to the page
section that explains the change, and an entry that needs you to do something
says so.

Each edition is reviewed by a person and covers a fixed span of dates, shown at
the top. When the period you pick reaches outside it, the page says that part is
not covered yet.

The timeline is not the release notes. [What's new](/whats-new) stays the
formal changelog of the version your instance runs, with every change in it.

## Turning it on

{{ brand }} features is off by default. An admin turns it on in
[Instance settings](/admin/server-config) with the **{{ brand }} features pages**
setting; it takes effect without a restart. While it is off, the {{ brand }} features pages
answer *not found* and the Help menu keeps pointing at the
documentation and the changelog.
