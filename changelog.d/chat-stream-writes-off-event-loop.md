### Fixed
- **A chat turn that calls tools no longer holds up other requests while it records them.** The audit row written for each tool call was inserted into the database on the server's event loop, so every other request on the process waited for each insert. It is now written on a worker thread, and a server shutdown waits for any write still in flight.
