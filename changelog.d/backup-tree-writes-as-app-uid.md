### Fixed

- The daily database backup job no longer writes or changes ownership as root inside the backup directory the application container controls; a compromised container could otherwise have overwritten host files through a planted link. Instances get this when they adopt the next infra tag.
