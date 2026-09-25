### Internal
- `config/schemas/ui-vocabulary.json` pins the state-panel kinds, AG-UI event
  types, nav styles and theme values to their runtime sources, so a client that
  imports the vocabulary cannot drift from the server
  (`tests/test_ui_vocabulary_contract.py`).
