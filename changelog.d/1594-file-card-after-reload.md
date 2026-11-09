### Fixed

- A file the agent delivers in a chat answer keeps its card under that answer after a page reload on instances without an object store, including local and on-prem installs without signed-URL distribution. Each turn now records the `outputs/` files it produced (TEAG-1594).
