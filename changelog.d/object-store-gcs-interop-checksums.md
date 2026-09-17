### Fixed
- **Signed-URL distribution and chat-artifact harvest now work against a
  Google Cloud Storage bucket.** The S3 object store now disables botocore's
  flexible checksums, which GCS's S3-interoperability endpoint rejects, so
  every upload used to fail with `SignatureDoesNotMatch` — the client falls
  back cleanly on an older botocore that predates that feature.
