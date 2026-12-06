### Internal
- **A Brain test run cannot change a real row.** While a Brain Score run that tests the Brain is bound, a
  database trigger on every table the Brain writes tags each insert with the run and refuses to update or delete a
  row the run did not write. The pre-PR guards lane now also checks the data-migration key map, account
  references and admin action categories, so a new table or route that misses one fails before CI.
