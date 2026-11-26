### Changed
- **Conversations under an app are saved and readable.** The Ask panel lists your conversations about the app from the server instead of this browser, so they follow you to another device and survive a cleared browser. Each tab shows the question instead of an identical icon, the 20 newest are shown with a link to All chats when there are more, and starting a new conversation keeps the earlier ones as tabs. Archive replaces Delete; the confirmation names the conversation, stays up for ten seconds, and Undo brings you back into it. The address carries the open conversation (`?chat=<id>`), so a reload or a mirrored Inbox item opens it again; a link to an archived or deleted conversation says so instead of opening an empty one.

### Fixed
- **Chat titles no longer start with "About the app … (data_app id: …)".** When a title is cut from the first message, the page context Agnes adds in front of a question is skipped.

### Internal
- `GET /api/chat/sessions?profile=data-app-ask&subject=<slug>` lists your newest live conversations with messages about that app (up to 21, so the panel can show 20 and say when older ones are in All chats), for callers who can open the app; adding `&chat=<id>` answers just that conversation when it is a live one of yours about the app, so a link resolves even outside the newest ones. Postgres only, like Ask itself; DuckDB answers an empty list.
