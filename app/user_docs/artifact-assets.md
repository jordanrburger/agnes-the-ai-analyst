---
title: Images, video, audio and files
summary: Store images, video, audio clips and files for an artifact, show them on its pages and see how much room is left.
section: Building with {{ brand }}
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

## Move images that are already inside a page

A page can carry images and media as long base64 text (`data:` addresses), which makes it heavy to
open and to edit. An editor runs `agnes artifact page convert-media <artifact> <page> --base-version N`
to store those as files and publish one new revision of the page that points at them. It converts
images and media of the types above in Markdown images and in the `src` of `img`, `video`, `audio` and
`source` tags and the `poster` of `video`; links, scripts, styles, comments, code examples and files of
any other type (SVG included) stay as they are and are counted in the answer. A page written as HTML keeps
its HTML; media that appears only in its Markdown companion stays inline too.

The conversion is all or nothing: if the page has more media than the admin's per-call limit, would
pass the limit of distinct files on one page or the artifact's storage limits, nothing is changed and
nothing is stored. The same happens when {{ brand }} cannot tell with certainty how the page would be read, for example a tag that is never closed or an `<svg>` that holds images; the answer names the construct. The base version must be the newest revision, so read the page again if someone else
published first. Retrying with the same key returns the original answer. Earlier revisions keep their
inline media, so the artifact's storage grows first and is not released by the conversion.

## Limits and cleanup

A single file, the size of all files of one artifact and the number of files are capped; an admin
changes the caps in server configuration. `agnes artifact asset list <artifact>` shows what is stored
and how much of the caps is used. A file no page uses is deleted after a grace period (7 days by
default). `agnes artifact asset delete <artifact> <hash>` starts that period right away for a file no
page uses, and sending the file again before it ends keeps it.

## Show a file on a page

Put the marker where the file belongs. In Markdown, `![A chart](agnes-asset:<hash>)` shows an image
and `[Download the data](agnes-asset:<hash>)` links to a file. A Markdown link to a stored video or audio
file, such as `[Demo clip](agnes-asset:<hash>)`, is shown as a player once the page is published, with the
link text underneath as its caption; you do not need a `<video>` tag. In HTML, the marker goes in the
`src` of an `img`, `video`, `audio` or `source` tag, in the `poster` of a `video` tag or in the `href`
of an `a` tag. A marker inside a code block or a code span is only text. Markers in an SVG `<image href>`, in `srcset` or in CSS are not recognized. Publishing is refused when a
marker names a file that is not stored yet, so upload first and publish second.

Readers see images, video and audio inline and can seek through video and audio. The preview in the web
editor still shows a video or audio link as a link; the player appears after you publish. Opening the
address of a video or audio file directly in the browser saves the file instead of playing it; play it
on the page. Any other file,
including SVG, HTML and PDF, downloads instead of opening, whatever it is called. The address a page
uses for a file works for 12 hours and only for the revision it was shown in; {{ brand }} checks again,
on every request, that the reader may still see the document, so removing someone's access, setting a
password or moving the document to the bin stops the files too. Copying such an address to someone else
gives them the file for as long as the address works, so share the document instead.

The text export and the raw view keep the markers, not addresses. A file that a saved draft uses is
kept until the draft is discarded. Once no revision and no draft uses a file, the grace period above
starts.

## Paste or drop in the editor

In the web editor, paste or drop an image into a document that is already saved as an artifact and
{{ brand }} uploads it as an asset and writes `![name](agnes-asset:<hash>)` for you. A progress
message shows while it uploads. You can drop MP4 and WebM video and MP3 and Ogg audio the same way;
they are added as a link to the file, which readers see as a player after you publish. If an upload fails, you see why and the document is left as it
was. The editor shows the image through your own signed-in session, so it appears there before you
publish, and only editors of the artifact can see it that way; the document keeps the marker, not the
address. A new document that has no artifact yet keeps the image inside the text, as before, and
video and audio need the document to be saved first.
