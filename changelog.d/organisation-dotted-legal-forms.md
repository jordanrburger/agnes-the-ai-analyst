### Fixed
- **An Entity List row with a dotted legal form now matches its plain name (`graph_record_organisations`).**
  "Kestrel Stavby a.s." and "Kestrel Stavby" count as one name, as do `s.r.o.`, `spol. s r.o.`, `S.A.` and other dotted
  spellings of a known legal form. Before, the dots split the form into separate words, so these rows never matched a
  mention of the plain name. Two rows that differ only in their dotted legal form now share a name, so a mention of it
  links to neither and goes on the review list.
