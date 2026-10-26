# Agnes icons

One set for navigation and the things people work with (agents, data, files, skills, memory and the rest). Decision D33 in `.claude/rules/frontend-decisions.md` has the rule.

## Use

| Where                | How                                                                                                                                                         |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| React                | `<AgnesIcon name="library" size={20} />`, `active` for the current destination. Item kinds keep using `KindTile` and `KindGlyph`, which draw from this set. |
| Server templates     | `{% import "macros/_agnes_icon.html" as agnes %}` then `{{ agnes.icon('library', 20, 'my-class', active=true) }}`                                           |
| Client-rendered rows | `window.AgnesIconSvg['library']` (an SVG string; loaded on every page with `kind_glyph.js`)                                                                 |

Controls that are not things (close, chevrons, more, filter, sort, copy) stay the design system's own icons.

## Drawing style

- 24 × 24 grid, outline at 1.6 with round caps and joins.
- Soft geometry: generous rounded corners and circles, the avatars' shape language.
- `body` is the object's main shape; it fills softly with the accent when the icon is active.
- `dots` are small solid glints, only where the object really has one (a lens, a clasp, a peak). Most icons have none.
- Agents is the avatar outline with its two eyes.

## Add or change an icon

1. Edit `agnes-icons.json` (`line`, optional `body`, optional `dots` as `[cx, cy, r]`).
2. Run `python scripts/agnes_icons.py` to regenerate the template macro and the script copy.
3. Use it through one of the three entry points above, never as an inline SVG.

`tests/test_agnes_icons.py` fails when the generated copies are stale or a template names an icon that is not in the set, and `KindGlyph.test.tsx` checks that React and the server pages draw the same thing.
