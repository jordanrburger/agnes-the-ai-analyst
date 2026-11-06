### Fixed
- **Filing a certification request with an out-of-range artifact version now
  answers 422 instead of 500.** `POST /api/certification-requests` refuses an
  `occurrence.version_number` above 2147483647 with a validation error before
  anything is written.
