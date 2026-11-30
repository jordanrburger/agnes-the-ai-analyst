### Fixed
- **Opening a viewer-mode artifact with many certified entries reads its cached numbers
  much faster.** Reading one entry's cached result now checks the connection and tool
  binding of that entry only, instead of every certified entry of the artifact.
