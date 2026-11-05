### Fixed

- **A file attached to a chat that has already started now reaches the agent's Docker sandbox.** The Docker provider shows the sandbox only the uploads that belong to the chat, and it linked them only when the sandbox started. So a file in the first message of a new chat worked, but a file pasted with Ctrl+V or chosen in the upload dialog later in the same chat never reached the sandbox, and the agent answered that the file did not exist. The chat's uploads are now linked again before each message reaches the running sandbox (#6509).
