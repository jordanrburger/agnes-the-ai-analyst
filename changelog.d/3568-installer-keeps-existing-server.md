### Changed

- The CLI installer (`/cli/install.sh`) no longer re-points a CLI configuration that already belongs to another server. It leaves that configuration unchanged and prints how to install into a second profile (`AGNES_PROFILE=<name>`). A configuration it cannot read as YAML is also left untouched, and the installer exits with an error naming the file.
