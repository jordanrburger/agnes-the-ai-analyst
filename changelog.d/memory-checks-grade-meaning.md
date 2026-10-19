### Changed

- Memory checks grade what an answer means, not its wording. A check written as phrases the answer must contain is judged as a claim, so a right answer in other words passes, and a phrase only a wrong answer would say fails an answer only when the answer actually asserts it. Word-for-word matches are still recorded beside each attempt but never decide it alone. This can change which proposals verify, and so which are applied automatically.

### Fixed

- The Checks panel on a proposal and a memory item shows each check's question, what a right answer says, the answers with and without the change and a one-sentence verdict, instead of the raw check settings (which showed `[object Object]`). A run that could not answer says what failed, such as a timeout or an engine error, instead of "0 of 0 passed".
