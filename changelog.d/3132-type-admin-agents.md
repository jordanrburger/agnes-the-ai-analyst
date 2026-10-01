### Added
- **`GET /api/admin/agents` returns the cross-owner agent inventory as JSON.**
  It carries every agent on the instance, whoever owns it. Each row shows the
  owner and whether that person is still active, what the agent reaches
  relative to its owner, the groups it is shared with and its live
  agent-token count. The response also carries the leaver counts that the
  `/admin/agents` warning strip shows. The endpoint is admin-only and is
  audited as `admin.agents_browse`, the same as the page (#3132).

### Internal
- `POST /api/admin/agents/{agent_id}/revoke-tokens` now declares a typed
  response model. The wire shape is unchanged (#3132).
