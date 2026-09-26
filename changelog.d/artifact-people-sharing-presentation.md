### Added
- **Presentation mode for artifacts.** A reader can present any artifact as
  slides from the reader menu ("Present") or by opening its link with
  `#present`/`#present=N`. Slides come from explicit `class="slide"` marks
  when the author used them, otherwise from `<hr>` runs or headings, falling
  back to one scrollable slide. Right/Space/PageDown, Left/PageUp and
  Home/End move between slides; Esc leaves full screen first, then the
  presentation.
