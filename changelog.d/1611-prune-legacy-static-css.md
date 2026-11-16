### Internal
- **The static stylesheets lost the rules and `--ds-*` tokens only the deleted
  Jinja pages used.** About half of the class selectors in
  `app/web/static` matched nothing any page renders; they are gone, along with
  `section_card.css`, `detail_menu.css` and `trustmark.css`. Nothing looks
  different. `scripts/css_unused.py` now lists any class or token the
  sheets define that nothing uses, and `scripts/verify_syncmap.py` fails when
  a new one appears outside `tests/snapshots/css_unused.txt`.
