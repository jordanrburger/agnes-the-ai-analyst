### Internal
- **Three guard tests that failed only in the merge queue now run on every pull request.** Between 22 November
  and 5 December four queue entries were removed by a guard test the pull request's own CI had not selected:
  the Vertex label call-site scan, the read-memo function registry and the trusted-label check of the
  false-outside-marks migration. Each is now a node id in `scripts/dev/guards_lane.txt`, so the `guards` job
  and the pre-push gate run it; together they take 2.2 seconds of measured test time.
