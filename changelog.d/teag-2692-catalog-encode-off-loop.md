### Fixed
- **Many `GET /api/v2/catalog` calls at once no longer slow every other request.** On an instance with
  thousands of registered tables the response was encoded to JSON on the server's event loop, which held up
  health probes, chat streams and other requests while it ran. The route now encodes the body in its worker
  thread; the response is byte-for-byte the same.
