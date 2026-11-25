### Internal
- **Corporate memory notes can hold a vector per embedding model.** Adds a vector table keyed by model for the notes index, the note search reads the vectors of the serving model, and the index job (paced like the Collections embedding job) builds the target model's vectors beside them. Nothing changes for an instance until the model switch is ready.
