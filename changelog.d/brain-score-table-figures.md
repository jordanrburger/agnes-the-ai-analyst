### Fixed
- **Brain Score: pasted tables become checks reliably, and "70.317" is read as a decimal.**
  An expected answer that holds a markdown table now gets one check per numeric cell, labelled
  by the row and the column and dated by its month, week or year column, the same every time
  (zeros included); the model reads only the prose around it. A figure such as `70.317` or
  `1.368` is read as a decimal when the text uses a dot as its decimal point elsewhere (and as
  thousands when it groups thousands with dots); when nothing in the text tells, saving it says
  it can be read either way and how to write it.
