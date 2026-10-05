### Internal
- Add a synthetic content corpus and content-lifecycle tests to `tests/remote`: every supported upload format and Agnes content type, checked by what the instance does with the content (search, preview, SQL, checksums, chat answers). The suite now deletes its personas' chats after each module so no parked chat sandbox outlives a run.
