### Added
- **Everyone who runs an agent, its owner included, is now warned at run start about the passthrough tools that are missing or limited for them, with the reason.** One snapshot, labelled "Passthrough tools, checked at run start", is taken when the run starts and reused by the new banner on a new chat, `agnes agent show`, `agnes agent ask`, scheduled and triggered run results, the `/agents` page and the agent's own instructions. Unattended API, schedule and trigger runs list write tools that are not approved in advance as limited, a count of tools hidden from you is carried everywhere, and a failed check is shown as failed instead of "everything available".

### Changed
- The agent's instructions no longer say "you are not the owner ... do not call them"; they separate tools that are unavailable (do not call) from tools that are limited (may be refused, so report the reason). Instances on the Docker engine are unchanged.
