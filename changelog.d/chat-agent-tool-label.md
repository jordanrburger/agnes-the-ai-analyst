### Fixed

- Web chat headlines a subagent dispatch as "Delegating to a subagent" whichever name the engine's SDK emits. The card knew only `Task`; the kai-agent engine emits `Agent`, which fell through to the generic humanizer and showed a bare "Agent".
