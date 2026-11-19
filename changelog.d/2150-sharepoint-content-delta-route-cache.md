### Changed

- The SharePoint content delta no longer asks Microsoft Graph about every scope of a drive at the start of every job. It remembers the answer for an hour and asks again when a scope's configuration changes. On a drive with hundreds of scopes this removes several minutes of setup from every job.
- The content delta log lines now show where a job spends its time: setup seconds, concurrency and its source, files per minute, downloads and megabytes, Graph requests, throttling and retry waits, and the peak number of files in flight.
