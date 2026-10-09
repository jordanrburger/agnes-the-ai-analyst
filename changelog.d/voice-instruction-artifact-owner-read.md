### Fixed

- Binding an instruction artifact to an agent with a selected data scope no longer always fails with `instruction_artifact_out_of_scope`. The artifact is now read with the agent owner's access: binding requires the owner to read it (`422 instruction_artifact_owner_cannot_read` otherwise), and chats and calls fail closed when the owner loses read. The caller still needs read on the artifact, and the agent's data scope is unchanged.
