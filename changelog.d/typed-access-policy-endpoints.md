### Internal

- The access-policy preview, preview-groups, revisions, builder-columns and compile endpoints declare typed responses, and the last three run in the threadpool instead of on the event loop.
