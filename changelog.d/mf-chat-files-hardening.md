### Fixed
- **A chat whose first message is only an attachment is titled by the file name.**
  It was left untitled or titled `uploads/<file>`.
- **Downloading an agent's output file through the agent API serves HTML and SVG
  as a plain download** with the same attachment headers as the web chat, rather
  than as renderable content.
- **An unreadable `.docx` or `.pptx` error suggests saving the file as a PDF.**
