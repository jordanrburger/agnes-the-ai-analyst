### Removed
- **Five Brain rollout switches are gone; their features stay on everywhere.** Chat memory
  (`chat_user_memory`), stopping a memory check that can no longer succeed
  (`memory_check_early_stop`), keeping knowledge about agreed definitions out of automatic approval
  (`memory_defined_term_guard`), merging related memory proposals (`memory_proposal_merge`) and
  storing a semantic source's git token in the vault (`semantic_source_vault_token`) no longer appear
  in server config. Each person still chooses on Settings › My memory whether the chat saves notes,
  asks first or remembers nothing. A leftover `features.chat_user_memory`,
  `features.memory_defined_term_guard`, `features.semantic_source_vault_token_enabled`,
  `corporate_memory_v2.check_early_stop` or `corporate_memory_v2.proposal_merge` value is ignored.
