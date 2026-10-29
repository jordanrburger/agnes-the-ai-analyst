### Fixed

- **Discuss in Agnes on a data app no longer fails to open.** Opening the chat from a data app's detail page always returned an internal server error, because the chat session API's response model only recognized an artifact as a conversation subject. The menu item and the "Discussing: <app name>" line now work as intended.
