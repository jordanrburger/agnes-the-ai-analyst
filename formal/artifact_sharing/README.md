# Artifact sharing (TLA+)

`ArtifactSharing.tla` models who an artifact's live data reaches and who may change that, under concurrency; the header maps every action to the code. Run one config from this directory:

    java -cp ~/.local/share/tla/tla2tools.jar tlc2.TLC -config ArtifactSharing.cfg ArtifactSharing.tla

A config whose first line is `\* EXPECT: violation <Invariant> — <reason>` documents an accepted limit: it passes when TLC reports exactly that invariant violated.
