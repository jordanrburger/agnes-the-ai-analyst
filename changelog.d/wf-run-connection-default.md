### Fixed
- A workflow that calls Linear, Slack or Jira without a binding for it now runs against the connection of that name, as the readiness check already said it would, instead of blocking at once.
- A blocked workflow run now shows what to do about a missing, switched-off or unconnected connection, with a link when you may use it, and a "Check readiness" link.
- A live workflow run no longer shows the sentence about the test-run replay in its header; it is now the hint of the "Replay as test run" button.
