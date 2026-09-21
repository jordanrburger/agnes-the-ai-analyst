// Bundle entry for app/web/static/vendor/codemirror.min.js.
//
// Nothing here is Agnes code — it is the list of CodeMirror exports the
// editor (app/web/static/js/issue_editor.js) uses, and only those. Adding a
// name here grows the bundle; a name the editor stops using should come out.
//
// Built by ./build.sh, which pins every version. See
// app/web/static/vendor/LICENSES.md for the recipe and the checksum.
export { EditorState, EditorSelection } from "@codemirror/state";
export { EditorView, keymap, Decoration, ViewPlugin, placeholder } from "@codemirror/view";
export { defaultKeymap, history, historyKeymap } from "@codemirror/commands";
export { syntaxTree, syntaxHighlighting, HighlightStyle } from "@codemirror/language";
export { markdown } from "@codemirror/lang-markdown";
export { tags } from "@lezer/highlight";
