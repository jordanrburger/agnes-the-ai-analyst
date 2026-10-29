### Internal

- The staged React agent builder at `/agents/build` gains its builder conversation: turns on the chat engine with the one-shot fallback, the turn card with its diff and Undo, file and screenshot attachments, starters, conversation restore and the template's suggested schedule. The builder turn and engine-reply endpoints now declare their response shape. People still see the current page until the flip.
