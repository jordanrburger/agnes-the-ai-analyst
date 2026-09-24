// Bundle entry for app/web/static/vendor/codemirror.min.js.
//
// Nothing here is Agnes code — it is the list of CodeMirror exports the
// editor (app/web/static/js/issue_editor.js) uses, and only those. Adding a
// name here grows the bundle; a name the editor stops using should come out.
//
// Built by ./build.sh, which pins every version. See
// app/web/static/vendor/LICENSES.md for the recipe and the checksum.
export { EditorState, EditorSelection, StateField } from "@codemirror/state";
export { EditorView, keymap, Decoration, placeholder } from "@codemirror/view";
export { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
export { syntaxTree, syntaxHighlighting, HighlightStyle } from "@codemirror/language";
// `markdownLanguage` as well as `markdown`, because `markdown()` defaults to
// plain CommonMark and the dialect the thread renders is GFM: without it
// `~~struck~~` parses as ordinary text in the box while it renders as
// strikethrough in the thread, which is the two surfaces disagreeing about
// their own words. Costs nothing — the GFM extensions are in the package
// either way.
export { markdown, markdownLanguage } from "@codemirror/lang-markdown";
export { tags } from "@lezer/highlight";
