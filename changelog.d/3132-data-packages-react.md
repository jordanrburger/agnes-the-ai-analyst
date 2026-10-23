### Changed

- Data packages (`/data-packages`, shown when named browse destinations are on) is now a React page on the same list as the Library: search, the Filter menu, table or cards, and the details panel beside the list. The previous page stays at `/_legacy/data-packages` for comparison. `GET /api/library/page` takes `destination=data_packages|memory` to return one destination's rows, heading and empty state.
