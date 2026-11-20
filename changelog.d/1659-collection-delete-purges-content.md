### Fixed

- Deleting a collection now removes its documents for good, not only hides them: the text, chunks, stored files and the graph facts that no other document supports are purged by a background job, the same purge a single-file delete uses. Removing a SharePoint connection, or unticking a scope whose collection no other scope uses, does the same for the files it synced, and keeps the collection only while it still holds files someone uploaded by hand. Before, all of it stayed in the database and graph answers for admins.
