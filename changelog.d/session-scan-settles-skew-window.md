### Fixed

- The session-processor sweep no longer re-hashes every uploaded session file on every tick. A file whose content check inside the mtime skew window matched is settled once, so the next sweep skips it on its mtime alone; on an instance with tens of thousands of uploaded sessions the sweep thread read the whole corpus every tick.
