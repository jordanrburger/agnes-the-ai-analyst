### Fixed

- Claude Code sessions upload from the workspace they ran in. The Claude Code SessionEnd hook now runs `agnes push --workspace .` from the folder the session ran in, as the Codex hook already passes its folder, so a first workspace keeps uploading after a second one is set up. Existing workspaces pick up the new hook on their next `agnes update`.
