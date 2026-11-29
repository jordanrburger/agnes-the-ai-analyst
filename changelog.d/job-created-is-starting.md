### Fixed
- **A job checked the moment it starts no longer fails as "The job's container
  never started".** The apps runner reported a job container that Docker had
  created but not yet started as finished without an exit code, so a service
  workflow that looked at its job right after starting it recorded a failed run
  while the job was about to run. Such a container now counts as running, and
  the run ends when the job does.
