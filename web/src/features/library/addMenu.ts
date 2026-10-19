import type { ViewId } from './types'
import type { PageAction, PrimaryAction } from '../../patterns'
import type { Entry, LibraryPage } from './types'

export type Dialog =
  | { type: 'upload'; files?: File[]; target?: string }
  | { type: 'folder' }
  | { type: 'pair'; seeds: Entry[] }
  | { type: 'move'; files: Entry[] }
  | { type: 'share'; entry: Entry }
  | { type: 'private'; entry: Entry }

export function addMenu(
  data: LibraryPage | undefined,
  open: (dialog: Dialog) => void,
  view: ViewId = 'all',
): PrimaryAction | undefined {
  if (!data) return undefined
  const menu = data.add_menu
  const items: Array<[boolean, PageAction, readonly ViewId[]]> = [
    [
      menu.upload,
      {
        label: 'Upload files',
        hint: 'Yours alone, and your agents can search it',
        onClick: () => open({ type: 'upload' }),
      },
      ['files'],
    ],
    [
      menu.upload,
      {
        label: 'New folder',
        hint: 'A place to group files',
        onClick: () => open({ type: 'folder' }),
      },
      ['files'],
    ],
    [
      menu.source,
      {
        label: 'Connect a source',
        hint: 'Warehouse, BigQuery, Databricks, files',
        href: '/admin/data-sources?add=1',
      },
      ['data'],
    ],
    [
      menu.tools,
      {
        label: 'Connect a tool server',
        hint: 'Tools an agent can call',
        href: '/admin/mcp-sources/new',
      },
      ['connections'],
    ],
    [
      menu.package,
      {
        label: 'New data package',
        hint: 'Governed tables analysts can query',
        href: '/admin/data-packages/new',
      },
      ['data'],
    ],
    [
      menu.apps,
      {
        label: 'Publish external apps',
        hint: 'Apps a connected server lists, cataloged here',
        href: '/admin/linked-apps',
      },
      ['apps'],
    ],
    [
      menu.build,
      {
        label: 'Build a skill',
        hint: 'Instructions an agent loads on demand',
        href: '/skills?type=skill',
      },
      ['skills'],
    ],
    [
      menu.build,
      {
        label: 'Build a plugin',
        hint: 'One install that hands over several things',
        href: '/skills?type=plugin',
      },
      ['skills'],
    ],
    [
      menu.agent,
      {
        label: 'Start an agent from a template',
        hint: 'Browse ready-made and shared agent templates',
        href: '/agents?view=templates',
      },
      ['skills'],
    ],
    [
      menu.agent,
      {
        label: 'Build an agent',
        hint: 'An assistant configured for your own use',
        href: '/agents?new=1',
      },
      [],
    ],
  ]
  const shown = items
    .filter(([on, , views]) => on && (view === 'all' || views.includes(view)))
    .map(([, action]) => action)
  return shown.length > 0 ? { label: 'Add', menu: shown } : undefined
}
