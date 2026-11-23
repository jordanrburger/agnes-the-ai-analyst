### Fixed

- A change notification from Microsoft Graph that is cut off before its body is read (Graph hanging up on a slow server) is answered with `499` and logged as one warning, instead of an unhandled `ClientDisconnect` error in the logs.
