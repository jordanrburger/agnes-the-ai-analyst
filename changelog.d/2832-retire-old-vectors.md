### Fixed
- **After an instance has moved to a new built-in embedding model, the old Collections chunk and corporate memory note vectors are removed.** They used to stay and kept the database about twice as large. The removal runs in the background in small batches, only for texts that already have their new vector, and starts only after search has switched to the new model.
