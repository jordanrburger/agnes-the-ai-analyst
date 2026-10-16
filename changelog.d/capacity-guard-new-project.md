### Fixed
- `customer-instance` Terraform module: `scripts/capacity-guard.sh` no longer stops the first apply of a new instance. A VM in a project the same plan creates has no project id at plan time, and `reserve` tried to hold capacity in project `null`; it now names that VM and leaves it unchecked, and `release` skips it.
