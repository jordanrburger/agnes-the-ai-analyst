### Changed
- **An agent reads an imported Power BI model without the clutter.** `get_semantic_context` leaves hidden datasets and metrics out of a listing and says how many (`hidden_omitted`). A full dataset adds `not_joinable` (inactive and many-to-many relationships to leave alone), and fields and metrics carry their Power BI `format`. Only models imported from Power BI are affected.
