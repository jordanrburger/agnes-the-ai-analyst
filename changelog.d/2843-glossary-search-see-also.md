### Changed
- **Glossary search also matches a term's see-also names.** A search for a synonym that an ontology lists under a term, such as "application" for the type `service`, now finds that term (Postgres instances) in `agnes glossary search`, the `glossary_search` tool and the API. Terms found only through a see-also name rank like any other match.
