### Internal
- Web unit tests that timed out on loaded merge-queue runners are fast again:
  the `ux-dates` and `ux-list-quick-filter` source scans parse each file once
  per run and skip files that cannot match, paging tests use a small page
  through the page-size constant instead of rendering 100 to 200 rows, tests
  that waited out a real poll or debounce advance fake timers, the metric-tile
  test asks for reduced motion instead of waiting out the count-up, and tests
  that chained several flows run one flow each. `vi.waitFor`, which gave up
  after 1 s, is replaced by Testing Library's `waitFor` and refused by lint.
  The Review test harness waits for its router to settle before a test ends,
  so a route still loading cannot fail the run after teardown.
