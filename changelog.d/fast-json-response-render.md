### Fixed

- Large API responses, such as a query returning many rows, no longer stall every other request while they are converted to JSON; the conversion is about ten times faster and its output is unchanged.
