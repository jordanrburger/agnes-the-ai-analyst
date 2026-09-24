### Fixed
- **Unattended approvals offer only the Agnes tools that can actually ask on
  this instance's chat runtime.** The builder and `agnes agent approvals list
  --available` listed every non-read-only Agnes tool, including ones the native
  sandbox never exposes and ones the kai engine never asks about, so an owner
  could store approvals that meant nothing. The native runner now offers its
  own write tools and the kai engine offers the foundation tools without a
  read-only hint.
- **An agent whose own MCP credential cannot be read no longer falls back
  to its owner's.** An undecryptable value, a ciphertext bound to another
  row, or a failed lookup now fails the call under the agent's identity
  instead of forwarding the owner's or the shared credential.
