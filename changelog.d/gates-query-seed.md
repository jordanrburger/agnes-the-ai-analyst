### Internal
- A frontend gate seed can return a path with a query string, so a page whose real state depends on its query is captured in that state. `/cli/auth/start` is now gated on its authorization form rather than the invalid-link view, and `/skills`, previously skipped because it bounces without `?type=`, is gated on the skill builder.
