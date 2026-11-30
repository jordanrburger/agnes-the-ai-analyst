### Added
- **Admins can give their own agents admin tools, per agent, from the agent panel.** An Admin
  tools card in the agent panel on Agents turns them on or off for the admin's own
  conversations with that agent; nobody else who talks to the agent is affected. Only an
  agent the admin owns that is not narrowed (all data, connections, memory and plugins) can
  have them. A person's default agent starts with them on, every other agent with them off.
  An agent without admin tools knows they exist: asked for something that needs admin rights,
  it says where to turn them on. An open conversation gets the change with its next message.
  The setting is `GET`/`PUT /api/me/preferences/admin-tools/agents/{agent_id}`.

### Removed
- **The `chat_admin_reads` and `chat_admin_writes` switches are gone.** Admin rights in an
  admin's own web conversation now follow the per-agent Admin tools setting above. Admin
  changes from such a conversation follow the admin change policy (`chat_admin_policy.*`:
  allow, ask on a card, or deny) on every Postgres-backed instance that can store secrets,
  except while `data_apps.allow_same_origin` is on. `chat_broker_admin_reads` still turns
  admin reads in chat off for the whole instance. A `features.chat_admin_reads` or
  `features.chat_admin_writes` key left in `instance.yaml` is ignored.
