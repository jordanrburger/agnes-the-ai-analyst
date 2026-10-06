---
title: What the chat knows about your data
summary: How {{ brand }} gives a new chat an overview of the tables, metrics and semantic models you can use, so it starts answering sooner.
section: Working with data
order: 15
requires: chat_data_overview
---

When you start a new chat, {{ brand }} hands the assistant a short overview of the data you can use, so it can plan an answer straight away instead of first looking up what exists.

## What the overview contains

- **The tables you use most.** Ordered by the queries you ran in the last 90 days, with their columns. If you have used few tables so far, the ones most used across your organization fill the list.
- **The other tables you can query**, one line each.
- **Metrics** with their agreed SQL. A metric that carries notes or a validation rule is listed without SQL, so the assistant reads the full definition before using it.
- **Semantic models** you can read, with their files.

It only ever shows what you could look up yourself: the same access rules apply as in [Finding and adding data](/documentation/finding-data) and [Metrics, definitions and the glossary](/documentation/metrics-and-definitions).

## When it is out of date

The overview is taken when the conversation starts. A table, column or metric added later is not in it, but the assistant can still look it up. To get a fresh overview, start a new chat.

## Descriptions that look like instructions

Table, column and metric descriptions are written by whoever registered them. A description that reads like an instruction to the assistant is left out of the overview and replaced with a short note, so it cannot steer the conversation.
