### Changed

- A note the chat proposes to remember now also carries a warning when it contains an email address or phone number, next to the existing warning for a note that reads like an instruction to the assistant. Both are shown on the proposal line, again beside Undo once the note is saved (so a detail added while editing is still pointed out), and returned in the note's `flags`; neither stops the note from being saved. A phone number counts only when it is dialable, so an order number or the digits of an IBAN are not flagged.

### Internal

- `GLOSSARY.md` keeps personal and corporate memory in one `## Memory` section that states the boundary between them, and defines Corporate Memory.
