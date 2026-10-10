### Added
- Design tokens for interaction states and corners: one hover wash, one pressed wash, one selected treatment (the sky accent), a focus halo for inputs, a disabled opacity, a modal backdrop, a strong border, and a radius scale (6 / 8 / 10 / 16px plus pill). New UI reads these instead of hand-written values.

### Changed
- Corners follow one scale on both the classic and React pages: buttons, inputs and every card are 10px (cards ranged from 8 to 18px), menus and popovers 16px, modals 24px like the design system's own.
- Hover looks the same on the sidebar, admin navigation, table and list rows, menus and secondary buttons: a light neutral wash. Selected items keep the sky tint, without an extra outline or edge bar. Segmented controls (Browse / Yours on Knowledge, the periods and views on Activity, the list/grid toggle) show the selected option as a white chip on a grey track.
- Keyboard focus shows the same outline on links, buttons, tabs and checkboxes that have no focus style of their own, instead of the browser's default ring.
- Disabled text is darker so it stays readable, and info notices use the sky blue of the rest of the UI instead of indigo.

### Fixed
- About 30 elements that referenced radius tokens which did not exist rendered with square corners; they now get the intended radius.
