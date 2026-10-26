### Added

- The artifact editor can have an assistant (part of the `artifact_web_editor` switch, off by default, needs an AI model). Select text, choose Rewrite, Shorten or Make formal, or type a request in the new Agnes tab, and review the proposal beside the text: Accept replaces it as one change that Undo brings back, Reject drops it. Each person has a daily spending limit (`artifacts.editor_assistant.daily_limit_usd`, default 2 USD) and admins can pick a model for it (`artifacts.editor_assistant.model`).
