### Added
- **Admins hear about failing internal jobs.** When knowledge packaging,
  knowledge digests, the memory loop (improvement, checks, rechecks, questions
  to people), the knowledge repository relabel sweep, the collection embedding
  backfill or the knowledge graph record reconcile fails, every admin gets one
  item in the Inbox. That includes a pass that finishes but reports errors for
  part of its work, such as a collection it could not package. The item names
  the job and the first error, stays one item however often the job fails, and
  is resolved on the job's next successful run. Before, these failures only
  reached the logs. See
  [Admin guide: alerts from internal jobs](/documentation/admin-internal-job-alerts).
