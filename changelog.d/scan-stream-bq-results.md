### Fixed
- **A large `agnes snapshot create` of a BigQuery table no longer OOM-kills
  the server.** `/api/v2/scan` materialized the whole BigQuery result in the
  app process, serialized it to Arrow IPC, then decoded that IPC again only to
  count its rows — about 3.7x the result size at peak, most of it never
  returned to the OS. A few million wide rows was enough to push the app past
  its memory limit and drop every open session. The result is now downloaded
  batch by batch and serialized as it arrives, so `api.scan.max_result_bytes`
  stops the download instead of trimming a result already held whole, and the
  row count comes from serialization. Measured on the same 242 MB snapshot:
  peak growth 882 MB before, 373 MB after.
