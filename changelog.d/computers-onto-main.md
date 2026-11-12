### Added
- **Computers: a persistent machine for each agent, with Docker, a browser
  and a screen the owner watches.** An agent's conversations and scheduled
  runs execute inside its computer, an Incus container or virtual machine on
  the instance's own host, so what the agent installs, downloads or starts is
  still there next time. The owner sees the screen live on `/computers`,
  takes control and hands back, browses the files and stops the services an
  agent started. Everything is behind rollout switches, off by default:
  - `computers`: the machines, a computer per agent with its own name, the
    owner's My computer, `/computers`, `agnes computer`, the agent tools for
    an agent's computer, and the fleet host setup the auto-upgrade tick runs
    (Incus, the storage pool, egress, the computers sidecar, the image); in a
    conversation, **Computer** next to Files opens the computer's live screen
    beside the chat, by itself when the agent starts using the browser or the
    owner takes control, and the conversation says "Starting your computer…"
    while it wakes;
  - `computer_browser`: the agent's browser on the computer's screen, with
    allowed sites; opening and reading pages runs without a card, anything
    else asks on the approval card;
  - `computer_logins`: saved logins the browser fills without the agent
    seeing the password, plus the hand request, where the agent asks its
    owner to take over;
  - `computer_teach`: Teach a task records what the owner does on the screen
    into a draft skill in the Library;
  - `computer_screens`: a screen and a browser profile for each agent on a
    shared computer, with the computer's shared login store;
  - `computer_snapshots`: restore points of a computer.

  An agent has passwordless `sudo` inside its computer and nowhere else: the
  host rejects the cloud metadata server for every computer and mounts the
  data disk `nosuid,nodev`, so root in a computer cannot reach the VM's
  service account or plant a setuid file in a shared folder.

  The host needs Incus 6.0.1 or newer and a boot disk with about 30 GB free
  for the storage pool; `docs/computers.md` has the host requirements and
  the fleet steps. The Action Review and the computer's list of reviewed
  actions are not part of this.
