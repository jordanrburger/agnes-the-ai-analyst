### Fixed
- **A form inside an artifact can be sent from the review page too.** A reader
  who filled in a form while leaving passage comments on the review page could
  not send it, because the form helper was only loaded on the plain document
  page. The review page now loads the form helper alone, with no data
  credential.
