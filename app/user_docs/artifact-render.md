---
title: Seeing a page in a browser
summary: Ask Agnes to open an artifact version or a web page in a headless browser and get screenshots and the errors it hit while loading.
section: Building with Agnes
order: 32
requires: artifact_render
---

## What a render is

A **render** opens one artifact version, or one web address, in a headless
browser on the Agnes server and gives back:

- a screenshot (PNG) for each screen size you asked for: `desktop`
  (1280×800), `tablet` (768×1024), `phone` (390×844) or your own `WIDTHxHEIGHT`,
  up to three;
- the errors the page logged to its console and the scripts that failed;
- requests that failed or answered with an error;
- whether the page finished loading or ran out of time, the address it ended
  on, and whether it is wider than the screen.

An artifact render is tied to the exact version and its content hash, so you
know which version the screenshots show.

A render helps you find defects. It does not prove a page looks right: one
browser at a few sizes can miss layouts, interactions and slow content.

## Asking for one

- **Agents** use the `artifact_render` tool and see the screenshots directly.
  An agent that built or changed an artifact should render it, look at the
  screenshots and quote the findings before it says the work is done.
- **From the command line**: `agnes render <artifact id or link> --viewport
  desktop --viewport phone`, or `agnes render https://example.com --url`. The
  screenshots are saved to the current folder (`--out` to choose another).

## Who can see what

- An artifact version opens with **your own** read access. When an agent
  asks, it opens with the agent's access, never more than the person it works
  for. If you lose access while a render runs, the page does not open.
- A web address opens with **no Agnes sign-in at all**, and only where your
  instance lets agent sandboxes reach: addresses inside your network and
  cloud metadata services are always refused. When sandbox internet access is
  off, only artifacts can be rendered.
- Results and screenshots are visible only to the person or agent that asked,
  and they are deleted after a while (an hour by default).

## When a render does not run

A render that could not run says so with `status: failed` and a reason, for
example `timeout`, `render_image_building` (the browser is being prepared,
try again in a few minutes) or `render_queue_full`. That says nothing about
the page itself. A failed render is not retried by itself; ask again.
