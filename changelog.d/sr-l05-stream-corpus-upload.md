### Fixed

- SR-L05: Uploading a file to a collection no longer holds the whole file (up to 100 MB) in server memory; it is written to disk as it arrives, so several large uploads at once no longer exhaust memory.
