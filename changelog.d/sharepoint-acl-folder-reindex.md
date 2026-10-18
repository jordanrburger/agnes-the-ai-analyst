### Changed

- SharePoint Folder Reindex under the Document read model: only a reader who can open the folder in SharePoint may start it (checked again when the job runs); a folder they cannot open answers like a missing folder. Reindexed files stay hidden until the next permission check, counts cover only files the reader may read, and the status and notification name no folder or file. Under the Collection read model nothing changes.
- Once a permission walk has started for a SharePoint connection, Folder Reindex Graph calls share that connection's rate budget with the permission walk and refresh.
