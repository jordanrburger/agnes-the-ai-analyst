### Fixed
- **Copying works on instances served over plain http.** "Copy launch command", the agent
  setup prompt and the `/setup` install script fall back to copying through the selection
  when the browser offers no async clipboard, as the pages did before they moved to React.
- **Home, chat and workflow Run now load on plain-http instances.** Browsers leave out
  `crypto.randomUUID` outside a secure context, and the app (and the design system's Avatar)
  called it on load; a polyfill now supplies it.
