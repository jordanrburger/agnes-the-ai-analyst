### Fixed
- **A message sent while viewing Agnes as another user no longer reads as a
  missing chat grant.** Read-only view-as refuses every write with
  `403 view_as_read_only`, and the chat client took every 403 for "You do not
  have access to chat — ask an administrator to grant it" — so an admin who
  typed a test message as a colleague went looking for a group grant the
  colleague already had. The client now reads the machine code the refusal
  carries (`chat.js::api()` and `chat_errors.js::requestErrorCopy` were
  reading `detail` alone) and says what actually happened: view-as is
  read-only, exit it to do this as yourself. The same sentence is used by the
  status pill on `/chat` and by every other surface's inline copy, so an
  upload or a row action refused in view-as says the same thing.
- **The Access page's "Add to this group" picker now shows what the group
  already reaches through Everyone instead of silently dropping it.** A
  candidate held by Everyone was excluded from the picker the same way as one
  granted to the group itself, so a search for it answered "Nothing left
  matches" — and because chat is seeded to Everyone on first boot, the one
  item called "Cloud chat" was missing from every other group's picker on
  every instance, with nothing saying why. Such a row is now listed under its
  section, unticked and not tickable, with "Everyone already has this — every
  account, this group included" and the `Everyone →` link to the grant that
  gives it. A grant the group holds directly is still withheld, as before.
