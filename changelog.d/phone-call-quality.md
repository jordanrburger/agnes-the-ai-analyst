### Fixed

- A workflow phone call now hangs up a few seconds after the agent says goodbye, instead of staying open until the call time runs out.
- An admin can turn on `voice.transcription_language_hint` so Czech phone calls are transcribed as Czech, so the written transcript and the call result no longer garble what the person said.
- The assistant starts answering a little sooner after the person says hello on a workflow call.
- An admin can turn on `voice.say_voice_follow_agent` so the opening lines of a workflow call are spoken in the same voice as the rest of the conversation.
- The opening of a workflow phone call no longer says that a written transcript is kept; it still says an AI assistant is calling on behalf of the workflow's owner.
