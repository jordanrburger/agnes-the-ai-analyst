import { createElement } from 'react'
import { KindTile } from '../../patterns/KindTile'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import { surfaceOfTab } from './state'
import type { Surface, ViewId } from './types'
import type { PageAction, PrimaryAction } from '../../patterns'
import type { Entry, LibraryPage } from './types'

export type Dialog =
  | { type: 'upload'; files?: File[]; target?: string }
  | { type: 'folder' }
  | { type: 'pair'; seeds: Entry[] }
  | { type: 'move'; files: Entry[] }
  | { type: 'share'; entry: Entry }
  | { type: 'private'; entry: Entry }
  | { type: 'package' }

const ADMIN = 'Admin'
export const UPLOAD_LABEL = 'Upload files'

const menuTile = (kind: KindGlyphName, tone: string) =>
  createElement(KindTile, { kind, tone, size: 28 })

const ADD_ANCHOR = 'lib-new'

export function addMenu(
  data: LibraryPage | undefined,
  open: (dialog: Dialog) => void,
  surface: Surface = 'library',
  tab?: ViewId,
): PrimaryAction | undefined {
  if (!data) return undefined
  const menu = data.add_menu
  const items: Array<[boolean, PageAction, ViewId, boolean?]> = [
    [
      menu.build,
      {
        label: 'Build a skill',
        icon: menuTile('doc', 'skill'),
        hint: 'One skill or a bundle of several',
        href: '/skills?type=skill',
      },
      'skills',
    ],
    [
      menu.build,
      {
        label: 'Build a plugin',
        icon: menuTile('plugins', 'plugin'),
        hint: 'A bundle of skills that install together',
        href: '/skills?type=plugin',
      },
      'plugins',
    ],
    [
      menu.build,
      {
        label: 'Upload a skill or plugin',
        icon: menuTile('doc', 'skill'),
        hint: 'A .zip from your computer, private until you share it',
        onClick: () => open({ type: 'package' }),
      },
      'skills',
    ],
    [
      menu.upload,
      {
        label: UPLOAD_LABEL,
        icon: menuTile('doc', 'file'),
        hint: 'Documents your agents can search',
        onClick: () => open({ type: 'upload' }),
      },
      'files',
    ],
    [
      menu.source,
      {
        label: 'Connect a data source',
        icon: menuTile('connection', 'data'),
        hint: 'Keboola, BigQuery, Snowflake, Databricks',
        href: '/admin/data-sources?add=1',
      },
      'data',
      true,
    ],
    [
      menu.package,
      {
        label: 'New data package',
        icon: menuTile('data', 'data'),
        hint: 'Governed tables analysts can query',
        href: '/admin/data-packages/new',
      },
      'data',
      true,
    ],
    [
      menu.tools,
      {
        label: 'Connect a tool',
        icon: menuTile('connection', 'plugin'),
        hint: 'Notion, Linear, Slack and more',
        href: '/admin/mcp-sources?add=1',
      },
      'connections',
      true,
    ],
  ]
  const shown = items.filter(
    ([on, , itemTab]) => on && surfaceOfTab(itemTab) === surface && (!tab || itemTab === tab),
  )
  const [first] = shown
  if (!first) return undefined
  if (shown.length === 1) return { ...first[1], tourAnchor: ADD_ANCHOR }
  const mixed = shown.some(([, , , admin]) => !admin)
  return {
    label: 'Add',
    tourAnchor: ADD_ANCHOR,
    menu: shown.map(([, action, , admin]) =>
      mixed && admin ? { ...action, group: ADMIN } : action,
    ),
  }
}

export function offersUpload(action: PrimaryAction | undefined): boolean {
  if (!action) return false
  const items = 'menu' in action ? action.menu : [action]
  return items.some((item) => item.label === UPLOAD_LABEL)
}

export function newFolderAction(
  data: LibraryPage | undefined,
  open: (dialog: Dialog) => void,
  slice: ViewId | null,
  holdsFiles = false,
): PageAction | undefined {
  if (!data?.add_menu.upload) return undefined
  if (slice !== 'files' && !(slice === null && holdsFiles)) return undefined
  return { label: 'New folder', onClick: () => open({ type: 'folder' }) }
}
