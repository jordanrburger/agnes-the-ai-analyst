### Fixed

- A delayed agent-run cancellation escalation no longer destroys a replacement sandbox. The teardown now revalidates under the session and dispatch locks that the cancellation is still unresolved and that the sandbox recorded for the run's dispatch is the one currently running, and refuses (leaving the cancellation requested for the sweep) when it cannot prove that.
