### Added
- **Fact extraction can show the model each attribute's type, allowed values and description.** With the
  `extraction_facts_attribute_detail` switch on (off by default), every attribute of an entity type gets its own
  line in the extraction prompt and the ontology builder's dry run, such as
  `priority (string; one of: low | medium | high | urgent): Priority set by the support desk`, so attributes that
  differ only in their allowed values no longer look alike. An attribute can take its values from a named list
  under the ontology's `controlled_vocabularies` with `vocab: <name>`. A value outside the list is kept and
  counted per attribute as `facts_off_vocabulary` in the run report. The ontology importer now keeps attribute
  descriptions. Switching it on changes the prompt fingerprint; with it off the prompt is unchanged.
