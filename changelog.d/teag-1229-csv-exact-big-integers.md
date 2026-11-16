### Fixed
- **A CSV with very long whole numbers (such as 18446744073709551615) now keeps every value exact, and a late huge value no longer rejects the file.** A column of whole numbers
  with one value beyond a 64-bit integer was read as a floating-point number, so every value in it was rounded (9007199254740993 became 9007199254740992), and a huge value that appeared only after
  the first 20,000 rows failed the whole upload with a raw conversion error. Such columns are now stored as an exact decimal, or as text beyond 38 digits, in collection uploads and in chat uploads saved as a queryable table.
