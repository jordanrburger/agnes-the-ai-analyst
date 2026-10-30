### Internal
- The facts-extraction tests that extract two documents in parallel give the
  stub model its replies by document rather than by call order, so the two
  replies can no longer swap when the second document reaches the stub first.
