### Internal

- Data sources: the staged React Add source wizard gains the Bundle and Share steps. Registered tables go into new packages (one package, one per bucket, or arranged per table) or into an existing package, and each new package is shared with groups as Optional or Automatic, with a group created on the spot if needed. Opened from the package builder (`?from=package-builder`), the wizard skips both steps and returns to the builder after registering. The page itself still serves the Jinja version.
