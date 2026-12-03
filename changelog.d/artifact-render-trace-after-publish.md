### Changed

- The artifact-publisher skill now has agents render every artifact with live data with the number trace after publishing, fix each number that does not match its source, and say which numbers could not be checked.

### Fixed

- A number trace no longer reports a correct number as a mismatch when its unit label contains a digit, such as `120 kg CO2e` or `120 m2`.
