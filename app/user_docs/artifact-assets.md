---
title: Images, video, audio and files
summary: Store images, video, audio clips and files for an artifact and see how much room is left.
section: Building with Agnes
order: 32
requires: artifact_knowledge_spaces
---

## What you can store

An editor of an artifact can store images, video, audio clips and other files for it. Run
`agnes artifact asset upload <artifact> <file>` and {{ brand }} prints a marker such as
`agnes-asset:<hash>`. The file is streamed, so large files do not fill your computer's memory.

{{ brand }} decides what a file is from its content, not from its name or the type your computer
reports. PNG, JPEG, GIF and WebP are images, MP4 and WebM are video, MP3 and Ogg are audio. Everything
else, including SVG, HTML and PDF, is stored as a plain file.

## Same file, stored once

A file is named by its content, so sending the same file again to the same artifact answers with the
file already stored instead of storing it twice. If an upload is cut off, send the same file again.
If {{ brand }} answers that the upload is in progress or the asset is being deleted, wait a moment and
send it again.

## Limits and cleanup

A single file, the size of all files of one artifact and the number of files are capped; an admin
changes the caps in server configuration. `agnes artifact asset list <artifact>` shows what is stored
and how much of the caps is used. A file no page uses is deleted after a grace period (7 days by
default). `agnes artifact asset delete <artifact> <hash>` starts that period right away for a file no
page uses, and sending the file again before it ends keeps it.

Pages cannot show these files yet; for now this stores them.
