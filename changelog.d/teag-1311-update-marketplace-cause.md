### Fixed
- **`agnes update` names why the marketplace step failed.** When a long `git clone` error pushed the
  real reason out of the report, the marketplace line showed only the start of the output ("Cloning
  into ...") and cut the closing `fatal:` line that says what went wrong, such as an HTTP 403 from a
  gateway that does not let the path through. The report now keeps the end of the message.
