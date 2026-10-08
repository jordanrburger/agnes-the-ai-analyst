### Fixed

- SR-L05: Uploading a file to a collection no longer holds the whole file (up to 100 MB) in server memory; it is written to disk as it arrives, so several large uploads at once no longer exhaust memory.
- SR-L05: Two collection files with identical content written at the same moment from an archive no longer share one temporary file name, so concurrent writers cannot clobber each other.
- SR-L05: A cancelled upload (client disconnect mid-transfer) on the session, chat and store upload endpoints now removes its temporary file instead of leaving it on disk.
- SR-L05: Leftover temporary upload files from a crashed server (killed mid-upload) older than a day are now removed the next time a file is stored in the same collection.
