### Fixed
- **Decision and question cards no longer appear under unrelated questions.** A card matched
  on wording at a similarity that unrelated questions reach with the default embedding model.
  For example, a question about a refund got a card about a bike frame warranty. The bar now
  depends on the model in use. A card about two answers or an unconfirmed fact also no longer
  matches on a common word such as "customer" that only appears in one of its statements.
