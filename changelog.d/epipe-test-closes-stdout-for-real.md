### Internal
- The chat-JSONL EPIPE test no longer flakes on Linux CI. It closed the child's
  stdout while the harness's own reader thread was parked in `select()` on that
  same fd — and on Linux a parked `select()`/`read()` holds the pipe's read end
  open for the duration of the syscall, so the child's remaining records were
  written *successfully* into a pipe the test believed it had closed. No EPIPE,
  no exit, and the 10s assertion blamed the CLI for the harness's dangling
  reference. `Child.close_stdout()` now stops and joins the reader before
  closing. Reproduced 9/10 on a loaded Linux box, 0/25 after; macOS never showed
  it, because `close()` there releases the fd out from under a parked `select()`.
