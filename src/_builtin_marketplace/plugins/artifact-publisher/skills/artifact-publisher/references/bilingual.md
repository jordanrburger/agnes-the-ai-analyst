# Artifacts in two languages

Read this when the person asks for a document in two languages (for example
Czech and English). Write one language otherwise. The pattern below is for
exactly two languages; for three or more, ask whether separate artifacts
per language are acceptable, because the switch and the comment pairing
below handle two.

A reader reads one language at a time and switches between them. Comments,
search and edits keep working in both only when the document is built this
way.

## The rules

1. **One artifact, both languages on the page.** Never two artifacts, one
   per language: comments, versions and sharing would split in two.
2. **Pair paragraph by paragraph.** Each paragraph, heading, list item or
   table cell holds both languages as sibling elements with a `lang`
   attribute, in the same order:

   ```html
   <p><span lang="cs">Ověření do pátku.</span> <span lang="en">Proof by Friday.</span></p>
   ```

   A sibling `<p lang="cs">` next to a `<p lang="en">` works too. Inside
   one parent, each language has the same number of `lang` siblings,
   because the n-th Czech one is read as the translation of the n-th
   English one. A comment made in one language is then highlighted on the
   whole paired block in the other language, so keep the pairs short: a
   block of more than 4,000 characters is not highlighted. Pairing whole
   sections per language risks that limit and highlights far more than the
   comment is about.
3. **Hide the other language with `display:none`, from the page root.**
   One class on `<html>` decides which language shows:

   ```css
   html:not(.en) [lang="en"] { display: none !important; }
   html.en [lang="cs"] { display: none !important; }
   ```

   Never swap the text with a script, translate on the fly, or remove the
   hidden language from the page: a comment is anchored to the words that
   were on the page when it was written, and replaced text loses it. Do
   not hide with `visibility`, `opacity` or by moving the text off screen:
   such text still counts as shown, so no translation is highlighted. Put
   `lang` only on content, never on the switch buttons or other controls,
   or the rules above hide them.
4. **A switch at the top, and a sensible default.** Two buttons with the
   language's own name (`Čeština`, `English`, or `CZ`/`EN` with an
   `aria-label` naming the language) and `aria-pressed`; the switch also
   sets `<html lang>`. The document cannot store the reader's choice, so
   an open starts in the default language unless the link names one:
   `?lang=<code>` on any artifact link (the readable `/a/` link or the
   reader `/p/` link) reaches the document's own `location.search`. Read it
   with `new URLSearchParams(location.search).getAll("lang")`, accept only
   a single value that is one of the document's two codes and fall back to the default otherwise. Make the
   default the language most readers need, share a link with `?lang=` for
   readers of the other language, or say in the message that shares the
   link that the other language is one click away.
5. **Language-neutral content once.** Numbers, charts, tables of data,
   code, names and logos appear once. Give a chart a title and axis labels
   in both languages (`Tržby / Revenue`) instead of drawing it twice.
6. **Headings hold both languages inside one heading element**, separated
   by a space (`<h2><span lang="cs">Plán</span> <span lang="en">Plan</span></h2>`),
   so the outline and section links see one heading per section.
7. **`markdown_source` mirrors the page.** Search finds sections by the
   Markdown headings, so use one heading per section with both languages
   (`## Plán / Plan`), then each paragraph in the default language followed
   by the other. Keep every sentence word for word the same as on the page:
   an edit has to find the old text in the Markdown too, and is refused
   when it is missing, differs or appears there twice.
8. **Prefer an HTML artifact or an HTML Page.** A Markdown Page renders
   the same HTML spans and styles, but keeping the pairs aligned by hand
   in Markdown is error-prone.

## Links to a passage

A link to a passage opens the document in its default language. A passage
in the other language is then hidden and the link does not switch the
language, so it lands nowhere. Share passage links to text in the default
language.

## Editing an existing bilingual artifact

Change both languages in the same version. With `artifact_edit`, read the
version's outline first: its span ids are single runs of text, not the
`<span lang>` elements, so a language span that contains bold text or a
link is several outline spans and needs one operation for each.
`artifact_edit` changes the same words in `markdown_source` by itself, which
works only when they match (rule 7). A sentence changed in one language only
leaves the translation wrong.

## A starting point

```html
<!doctype html>
<html lang="cs">
<head>
<meta charset="utf-8">
<style>
  html:not(.en) [lang="en"] { display: none !important; }
  html.en [lang="cs"] { display: none !important; }
</style>
</head>
<body>
<nav>
  <button type="button" data-set-lang="cs" aria-label="Čeština">CZ</button>
  <button type="button" data-set-lang="en" aria-label="English">EN</button>
</nav>
<h1><span lang="cs">Plán na čtvrtletí</span> <span lang="en">Quarter plan</span></h1>
<p><span lang="cs">Ověření do pátku.</span> <span lang="en">Proof by Friday.</span></p>
<script>
(function () {
  var root = document.documentElement;
  function setLang(lang) {
    root.classList.toggle("en", lang === "en");
    root.setAttribute("lang", lang);
    document.querySelectorAll("[data-set-lang]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-set-lang") === lang));
    });
  }
  document.querySelectorAll("[data-set-lang]").forEach(function (b) {
    b.addEventListener("click", function () { setLang(b.getAttribute("data-set-lang")); });
  });
  var asked = new URLSearchParams(location.search).getAll("lang");
  asked = asked.length === 1 ? asked[0] : "";
  setLang(asked === "en" || asked === "cs" ? asked : "cs");
})();
</script>
</body>
</html>
```

With a design system, keep its starter and add only the `lang` pairs, the
two CSS rules and the switch.
