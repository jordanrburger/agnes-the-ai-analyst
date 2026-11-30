### Changed
- **The workflow designer keeps one conversation per workflow, with Start
  over.** **Start over** in the designer's header replaces New conversation
  and Show earlier conversation: the designer forgets what was said, and the
  messages stay above a **Context cleared** line to read. It works whether or
  not `/clear` is turned on for chat. When a designer conversation reaches its
  length limit, the designer starts over by itself and the line says so,
  instead of refusing the next message. See
  [Changing a workflow with the designer](/documentation/workflow-designer).

### Fixed
- **The workflow designer says when the chat limit stops it from opening.**
  Instead of "could not be opened", it says you have reached the limit of
  chats running at once, and **Try again** opens it once one has finished.
- **`/clear` no longer leaves a "/clear" message under its Context cleared
  line.** The echo the server sends to every open tab put the command back
  into the conversation after the line had replaced it.
