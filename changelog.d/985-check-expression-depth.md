### Fixed
- **A workflow step's check that nests too deeply is refused when it is
  saved.** A check written as an expression with more than six levels of
  parentheses used to pass validation and then fail the run with an internal
  error; it is now refused at save as an invalid expression, and a version
  saved before this treats such a check as one the engine cannot evaluate
  instead of failing the run.
