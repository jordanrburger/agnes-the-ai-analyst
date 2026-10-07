import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { OverviewSearch, PackageOverview } from './types'

export function overviewApi(api: ApiClient) {
  return {
    get: (pkg_id: string, search: OverviewSearch): Promise<PackageOverview> =>
      unwrap(
        api.GET('/api/admin/data-packages/{pkg_id}/overview', {
          params: {
            path: { pkg_id },
            query: {
              from: search.from,
              // The route only threads `user`/`group` through when `from`
              // matches — app/api/data_packages.py's own gate, mirrored here
              // so a stray query param never reaches the server for nothing.
              user: search.from === 'simulate' ? search.user : undefined,
              group: search.from === 'access' ? search.group : undefined,
            },
          },
        }),
      ),
  }
}
