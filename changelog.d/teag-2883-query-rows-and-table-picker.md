### Added
- **A workflow's fixed query shows the rows it read, and you pick its table by name.** On the run page, a
  **Run a fixed query** step shows how many rows came back and the first 20 as a table under **Data the query
  read**, with the whole answer under **Show the step output**. In the diagram editor, **Insert a table…** above the query
  picks a table you can read by its name, including one made from a file uploaded to the Library, and writes its
  quoted name into the SQL. **Tables it reads** under the query names the tables it reads. The Library page of
  an uploaded spreadsheet or CSV shows the name of the table it became, with a copy button. See
  [Data for workflow agents](/documentation/workflow-data).

### Changed
- **An uploaded file's table is listed by the file's name in a workflow's Agnes data.** `GET /api/catalog/tables`
  now returns each table's `display_name` and `query_name` (the name to write in SQL), and the file page API
  returns the `tables` the file became.
