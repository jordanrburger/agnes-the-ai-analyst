import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type CodeTree = components['schemas']['CodeTreeOut']
export type CodeEntry = components['schemas']['CodeEntryOut']
export type CodeFile = components['schemas']['CodeFileOut']
export type CodeChanges = components['schemas']['CodeChangesOut']
export type CodeFileChange = components['schemas']['CodeFileChangeOut']

export function dataAppCodeApi(api: ApiClient) {
  return {
    tree: (slug: string, q: { ref?: string; base?: string }): Promise<CodeTree> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/code/tree', {
          params: { path: { slug }, query: { ref: q.ref, base: q.base } },
        }),
      ),
    file: (slug: string, path: string, ref?: string): Promise<CodeFile> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/code/file', {
          params: { path: { slug }, query: { path, ref } },
        }),
      ),
    changes: (slug: string, q: { base?: string; head?: string }): Promise<CodeChanges> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/code/changes', {
          params: { path: { slug }, query: { base: q.base, head: q.head } },
        }),
      ),
  }
}
