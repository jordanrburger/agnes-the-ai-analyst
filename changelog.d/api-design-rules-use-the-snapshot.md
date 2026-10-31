### Internal
- The API design-rule tests read the committed OpenAPI snapshot, which the
  snapshot test keeps equal to the live schema, instead of building a second
  app and generating its schema during setup. On a busy single-CPU runner
  that setup alone passed the 60-second test timeout.
