### Fixed

- Emphasis in an issue comment is parsed the way CommonMark specifies, so what the reply box previews is what the thread renders. The renderer scanned forward from each `*` or `_` for a closer, which matched the first opener rather than the nearest, knew nothing of punctuation flanking, and had no rule of three. `use **/*.csv as the glob` came out as `use *<em>/</em>.csv`: text nobody typed, and text the box itself never showed, since it parses with CodeMirror's own grammar. Flanking now uses CommonMark's own definition of punctuation, every character in the Unicode `P` or `S` categories, read a whole character at a time, so a price, a temperature or an emoji beside a marker behaves the way the spec says: `the invoice shows €_500_€` and `deploy went fine 🚀_finally_🚀` italicise where they used to render literally. The renderer matches the reference implementation on 8000 fuzzed inputs and on CommonMark's own emphasis corpus, bar the two deviations it makes on purpose: no backslash escapes, no raw HTML.
- A comment nesting emphasis thousands deep, which a synced tracker comment can be, overflowed the stack while rendering. That was caught one level up and dropped the whole comment to plain text. Emphasis nesting is now bounded like list nesting already was, and delimiters past the bound stay literal.
- A comment of nothing but `**a ` repeated to the 8000 character cap took 27 ms to render and now takes 1.8 ms.

### Changed

- The reply box has no hint line under it. It named the constructs the dialect renders, and every one of them is a button on the toolbar above with a tooltip. The glob warning it also carried went with it: its own example, `*.csv` next to `**/`, is measurably not a line that loses anything.
