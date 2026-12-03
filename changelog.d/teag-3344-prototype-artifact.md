### Internal
- **A prototype branch can be shared as one private artifact.** `scripts/dev/prototype_artifact.py publish --profile dev`
  records the local demo world, builds the branch's real React app into one self-contained document that replays the
  recording inside the artifact reader's sandbox (unrecorded reads marked Not recorded, writes marked Simulated and never
  sent) and publishes it as a private artifact; it refuses any source but the seeded local demo instance and any
  document that carries a credential or an address outside the demo world.
