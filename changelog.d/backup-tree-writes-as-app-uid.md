### Fixed

- The daily database backup job no longer writes or changes ownership as root inside the backup directory the application container controls; a compromised container could otherwise have overwritten host files through a planted link. An existing VM gets this when it is replaced with the next infra tag, because Terraform does not update the startup script of a running VM.
