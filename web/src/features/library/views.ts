import type { SavedViewsConfig } from '../../patterns'
import { nextSearch, sameSearch, viewSearch, type LibrarySearch } from './state'
import { SURFACE_PATHS, surfaceOfView } from './state'
import type { Surface, ViewId } from './types'

export const VIEWS_STORAGE_KEYS: Record<Surface, string> = {
  library: 'agnes.library.views',
  plugins: 'agnes.plugins.views',
}

export interface LibraryDisplay {
  fields: string[] | null
}

export const VIEW_LABELS: Record<ViewId, string> = {
  data: 'Data',
  files: 'Files',
  memory: 'Memory',
  skills: 'Skills',
  plugins: 'Plugins',
  connections: 'Connections',
}

export const SURFACE_TITLES: Record<Surface, string> = { library: 'Library', plugins: 'Plugins' }

export const SURFACE_SUBTITLES: Record<Surface, string> = {
  library: 'Data, files and memory your agents can use.',
  plugins: 'Skills, plugins and the tools your agents connect to.',
}

export const SLIM_LIBRARY_SUBTITLE = 'Data and files your agents can use.'

export const ALL_LABEL = 'All'

const fieldKey = (fields: string[] | null) => (fields === null ? null : [...fields].sort())

export const sameDisplay = (a: LibraryDisplay, b: LibraryDisplay) =>
  JSON.stringify(fieldKey(a.fields)) === JSON.stringify(fieldKey(b.fields))

export const defaultDisplay = (): LibraryDisplay => ({ fields: null })

export function viewHref(
  search: LibrarySearch,
  surface: Surface = 'library',
  pathOverride?: string,
): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(nextSearch(search)))
    if (typeof value === 'string') params.set(key, value)
  const text = params.toString()
  const path = pathOverride ?? SURFACE_PATHS[search.view ? surfaceOfView(search.view) : surface]
  return text ? `${path}?${text}` : path
}

export const savedConfig = (surface: Surface): SavedViewsConfig<LibrarySearch, LibraryDisplay> => ({
  storageKey: VIEWS_STORAGE_KEYS[surface],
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
})

export { sameSearch }
