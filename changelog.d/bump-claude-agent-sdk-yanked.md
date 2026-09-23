### Internal
- `uv.lock` moves `claude-agent-sdk` from 0.2.88 to 0.2.157. The 0.2.88
  release is yanked on PyPI with a notice that it will be deleted, which
  would break every install from the lock (CI, the image build); the
  replacement carries no API change the runner or its tests notice.
