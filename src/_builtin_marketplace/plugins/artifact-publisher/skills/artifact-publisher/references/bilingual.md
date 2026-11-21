# Artifacts in two languages

Read this when the person asks for a document in more than one language
(for example Czech and English). Write one language otherwise.

A reader reads one language at a time and switches between them. Comments,
search, links to a passage and edits must keep working in both. They do
only when the document is built this way.

## The rules

1. **One artifact, both languages on the page.** Never two artifacts, one
   per language: comments, versions and sharing would split in two.
2. **Pair paragraph by paragraph.** Each paragraph, heading, list item or
   table cell holds both languages as sibling elements with a `lang`
   attribute, in the same order:

   ```html
   <p><span lang="cs">Ověření do pátku.</span><span lang="en">Proof by Friday.</span></p>
   ```

   A sibling `<p lang="cs">` next to a `<p lang="en">` works too. Inside
   one parent, each language has the same number of `lang` siblings,
   because the n-th Czech one is read as the translation of the n-th
   English one. Do not wrap a whole section per language: a comment can
   only be shown in the other language when its translation is a short
   block (under 4,000 characters).
3. **Hide the other language with `display:none`, from the page root.**
   One class or attribute on `<html>` decides which language shows:

   ```css
   html:not(.en) [lang="en"] { display: none !important; }
   html.en [lang="cs"] { display: none !important; }
   ```

   Never swap the text with a script, translate on the fly, or remove the
   hidden language from the page. Comments are anchored to the text that
   was on the page when they were written; replaced text loses them.
   Do not hide with `visibility`, `opacity` or by moving the text off
   screen: the other language would not be found as hidden.
4. **A switch at the top, and a sensible default.** Two buttons (`CZ`,
   `EN`) with `aria-pressed`; the switch also sets `<html lang>`. The
   document cannot store the reader's choice, and the reader link does not
   pass parameters into the document, so every open starts in the default
   language: make it the language most readers need, and say in the
   message that shares the link that the other language is one click away.
5. **Language-neutral content once.** Numbers, charts, tables of data,
   code, names and logos appear once. Give a chart a title and axis labels
   in both languages (`Tržby / Revenue`) instead of drawing it twice.
6. **Headings hold both languages inside one heading element**
   (`<h2><span lang="cs">…</span><span lang="en">…</span></h2>`), so the
   outline, section links and search see one heading per section.
7. **`markdown_source` carries both languages**, each section in the
   default language first and then the other, so other agents and the
   Markdown export get every word.
8. **Use an HTML artifact or HTML Page.** A Markdown Page cannot hide a
   language, so it shows both at once.

## Editing an existing bilingual artifact

Change both languages in the same version: with `artifact_edit`, one
operation per language span. A sentence changed in one language only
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
<nav><button data-set-lang="cs">CZ</button> <button data-set-lang="en">EN</button></nav>
<h1><span lang="cs">Plán na čtvrtletí</span><span lang="en">Quarter plan</span></h1>
<p><span lang="cs">Ověření do pátku.</span><span lang="en">Proof by Friday.</span></p>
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
  setLang("cs");
})();
</script>
</body>
</html>
```

With a design system, keep its starter and add only the `lang` pairs, the
two CSS rules and the switch.
