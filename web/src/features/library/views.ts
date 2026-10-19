import type { SavedViewsConfig } from '../../patterns'
import { nextSearch, sameSearch, viewSearch, type LibrarySearch } from './state'
import type { LibraryPage, ViewId } from './types'

export const VIEWS_STORAGE_KEY = 'agnes.library.views'

export interface LibraryDisplay {
  fields: string[] | null
}

export const VIEW_LABELS: Record<ViewId, string> = {
  all: 'Overview',
  data: 'Data',
  files: 'Files',
  memory: 'Memory',
  skills: 'Skills',
  apps: 'Apps',
  connections: 'Connections',
}

const VIEW_LEDES: Record<Exclude<ViewId, 'all'>, string> = {
  data: 'Governed data you can query and prepared analyses you can run.',
  files:
    'Documents you uploaded and files your agents saved. Reports and pages you publish live in Artifacts.',
  memory: 'Curated organizational knowledge. Your agents take all of it into account.',
  skills: 'Skills and plugins. Add one and your agents can use it.',
  apps: 'Hosted apps running next to your data.',
  connections: 'External systems your agents can use. Some need your own sign-in.',
}

export const alwaysLede = (id: ViewId, brand: string): string | undefined =>
  id === 'data'
    ? `You and ${brand} can use everything here.`
    : id === 'files'
      ? `You and ${brand} can search all of these.`
      : undefined

export const homeLede = (brand: string) => `What you and ${brand} can use, and what you can add.`

export const viewTitle = (id: ViewId): string => (id === 'all' ? 'Library' : VIEW_LABELS[id])

export const viewLede = (
  id: ViewId,
  page: LibraryPage | undefined,
  brand: string,
): string | undefined => (id === 'all' ? (page ? homeLede(brand) : undefined) : VIEW_LEDES[id])

const fieldKey = (fields: string[] | null) => (fields === null ? null : [...fields].sort())

export const sameDisplay = (a: LibraryDisplay, b: LibraryDisplay) =>
  JSON.stringify(fieldKey(a.fields)) === JSON.stringify(fieldKey(b.fields))

export const defaultDisplay = (): LibraryDisplay => ({ fields: null })

export function viewHref(search: LibrarySearch): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(nextSearch(search)))
    if (typeof value === 'string') params.set(key, value)
  const text = params.toString()
  return text ? `/library?${text}` : '/library'
}

export const savedConfig: SavedViewsConfig<LibrarySearch, LibraryDisplay> = {
  storageKey: VIEWS_STORAGE_KEY,
  parse: ({ search, display }) => {
    const fields = (display as Partial<LibraryDisplay> | undefined)?.fields
    return {
      search: viewSearch(nextSearch((search ?? {}) as LibrarySearch)),
      display: {
        fields: Array.isArray(fields)
          ? fields.filter((k): k is string => typeof k === 'string')
          : null,
      },
    }
  },
  viewSearch,
}

export { sameSearch }
