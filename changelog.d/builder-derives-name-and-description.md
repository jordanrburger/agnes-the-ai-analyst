### Changed

- The Library builder's assistant now fills the name and the description on its first substantive turn, instead of writing the body and then spending two more turns collecting them. Both are derivable from what the author has just said, and the slot order made the author sit through questions about a handle and a trigger the assistant could already infer. Measured against the live provider on an empty panel, three runs each: the first turn's patch carried only `body` before, and `name` + `description` (and often `category`) after.
