### Fixed

- A background agent job that resumes waiting on a turn still running in another app process (for example during a deploy overlap) now watches for that turn's stored answer instead of taking the session over, which used to stop the running turn and send the prompt to the agent a second time.
