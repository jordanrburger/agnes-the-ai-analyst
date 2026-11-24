### Fixed
- **Graph name matching works for names in any script.** Match keys no longer drop
  every non-ASCII letter: "Dvořák" now matches "Dvorak", "Zürich" no longer breaks into
  `z` and `rich`, and Cyrillic, Greek, Han, Hangul and Thai names get keys. Accents are
  folded only on Latin and Greek letters; other scripts keep their letters. A name written
  with Han, kana or Hangul characters needs two characters for a key instead of three, and
  is never read as an initial. Identifying attributes such as a SKU are still compared
  letter for letter, so `MØ-123` and `MO-123` stay different products. Names in plain ASCII
  get the same keys as before. Where keys were already stored (a resolution switch was on,
  or `scripts/facts_resolution_plan.py --write-keys` ran), run the script once with the new
  `--rebuild-keys`, and with `--word-order` where `graph_word_order_key` is on (otherwise word-order
  keys are left as they are): it drops each
  name's stored automatic keys and writes them again, and keeps reviewed merges.
