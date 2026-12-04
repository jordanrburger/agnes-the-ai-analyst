### Changed

- Collections search uses the saved ontology as a map by default (switch `ontology_query_map`): a question that names an ontology term is also searched with the term's other names. Only terms of semantic models the person can read are used; an instance that set the switch to `false` keeps it off.
