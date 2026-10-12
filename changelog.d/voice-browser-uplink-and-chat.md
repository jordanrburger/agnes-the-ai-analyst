### Fixed
- **An agent on a browser call now hears you.** The browser sent the
  microphone in 20 ms pieces, which the voice model never picked up as speech,
  so the agent greeted the caller and then stayed silent. The browser now sends
  100 ms pieces.
- **A call transcript can be continued in text.** Typing into a call's
  transcript chat answered "engine_session_unusable" because the conversation
  id was not in the format the chat engine accepts. New call transcripts get an
  id the engine accepts; transcripts of earlier calls stay readable.
- **Calling from the chat page.** A chat with an agent that takes calls now
  shows a phone button beside **Send** that starts the same browser call as the
  agent's card on the Agents page.
