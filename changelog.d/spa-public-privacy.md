### Internal

- The React shell can serve signed-out pages: a route record with `public: true` renders in a bare chrome without a session, and `redirect` sends it to an operator-configured URL instead. `/privacy` gets a staged React head built on it; users still see the Jinja page until the next flip batch.
