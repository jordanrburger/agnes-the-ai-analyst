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

const ADMIN = 'Admin'

export function addMenu(
  data: LibraryPage | undefined,
  open: (dialog: Dialog) => void,
  view: ViewId = 'all',
): PrimaryAction | undefined {
  if (!data) return undefined
  const menu = data.add_menu
  const items: Array<[boolean, PageAction, readonly ViewId[], boolean?]> = [
    [
      menu.build,
      {
        label: 'Build a skill',
        hint: 'One skill or a bundle of several',
        href: '/skills?type=skill',
      },
      ['all', 'skills'],
    ],
    [
      menu.upload,
      {
        label: 'Upload files',
        hint: 'Documents your agents can search',
        onClick: () => open({ type: 'upload' }),
      },
      ['all', 'files'],
    ],
    [
      menu.source,
      {
        label: 'Connect a data source',
        hint: 'Keboola, BigQuery, Snowflake, Databricks',
        href: '/admin/data-sources?add=1',
      },
      ['all', 'data'],
      true,
    ],
    [
      menu.package,
      {
        label: 'New data package',
        hint: 'Governed tables analysts can query',
        href: '/admin/data-packages/new',
      },
      ['data'],
      true,
    ],
    [
      menu.apps,
      {
        label: 'Add an app from a tool',
        hint: 'Apps a connected tool offers',
        href: '/admin/linked-apps',
      },
      ['apps'],
      true,
    ],
    [
      menu.tools,
      {
        label: 'Connect a tool',
        hint: 'Notion, Linear, Slack and more',
        href: '/admin/mcp-sources/new',
      },
      ['all', 'connections'],
      true,
    ],
  ]
  const shown = items.filter(([on, , views]) => on && views.includes(view))
  const [first] = shown
  if (!first) return undefined
  if (shown.length === 1) return first[1]
  const mixed = shown.some(([, , , admin]) => !admin)
  return {
    label: 'Add',
    menu: shown.map(([, action, , admin]) =>
      mixed && admin ? { ...action, group: ADMIN } : action,
    ),
  }
}

export function newFolderAction(
  data: LibraryPage | undefined,
  open: (dialog: Dialog) => void,
  view: ViewId,
): PageAction | undefined {
  if (!data?.add_menu.upload || view !== 'files') return undefined
  return { label: 'New folder', onClick: () => open({ type: 'folder' }) }
}
