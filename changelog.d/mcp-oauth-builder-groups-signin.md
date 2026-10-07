### Fixed

- The MCP builder keeps the group picker for a server that signs people in through OAuth, so an admin can choose who may use it before any tool is listed, and saving it now registers the OAuth client and goes straight to the service's sign-in page. After sign-in, the server's tools are listed and given to the chosen groups; tools that change data stay off until allowed per tool.
