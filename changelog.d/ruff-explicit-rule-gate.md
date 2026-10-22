### Internal
- CI blocks on `ruff check .` over the whole tree with an explicit rule set
  (pyflakes plus bugbear `B006`, `B008`, `B017`, `B023`) and the ruff version
  `uv.lock` pins; the tree was cleaned to pass it (unused imports and
  variables, duplicate definitions, a duplicate server-config key, undefined
  annotation names, `pytest.raises(Exception)` narrowed to the real error).
