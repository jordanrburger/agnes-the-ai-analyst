### Fixed
- React pages no longer draw a box inside a box: a table in a section card now runs to the card's edges, with its columns aligned to the card heading, instead of sitting in its own bordered frame with extra inset.
- Empty and error states on React pages take one layer of padding and sit left-aligned; inside a card or a table row they read as a line of text instead of a tall dashed panel, and a blocked or failed state keeps its warning or error tone as a tinted line with a coloured left edge.
- The delivery read-out on a data package's detail page no longer draws its own border inside the sharing card.
- Plain links on React pages use the theme's link colour instead of the browser's default blue, and consecutive paragraphs in a card are spaced apart.

### Internal
- A layout gate (`web/gates/layout.spec.ts`, `pnpm --dir web gates:layout`, part of `pnpm gates`) renders every React page and fails on nested bordered frames, padding stacked from two layers, and links left in the browser's default colour.
