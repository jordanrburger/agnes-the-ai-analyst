import type { components, operations } from '../../api/schema'
import type { SignInState } from '../../patterns'
import { SECTION_HINTS } from './display'

type Schemas = components['schemas']

export type LibraryPage = Schemas['LibraryPageResponse']
export type LibrarySection = Schemas['LibraryPageSection']
export type LibraryRow = Schemas['LibraryPageRow']
export type RowPage = Required<Schemas['LibraryRowPage']>
export type FolderFiles = Schemas['LibraryFolderFilesResponse']
export type FolderFile = Schemas['LibraryFolderFile']
export type AddMenu = Schemas['LibraryPageAddMenu']
export type AgentRef = Schemas['LibraryAgentRef']
export type PluginDetail = Schemas['PluginDetailResponse']
export type LibraryDestination = Schemas['LibraryPageDestination']
type PageQuery = operations['get_library_page_api_library_page_get']['parameters']['query']
export type LibraryDestinationKey = NonNullable<NonNullable<PageQuery>['destination']>

export interface ActionState {
  available: boolean
  reason: string | null
  label: string | null
}

export interface AccessBlock {
  member?: boolean
  actions?: { add?: ActionState; remove?: ActionState }
}

export interface SectionInfo {
  key: string
  tab: string
  label: string
  kind: string
  glyph: string
  hint: string
  band_link: { href: string; label: string } | null
}

export interface Entry {
  key: string
  id: string
  kind: string
  name: string
  description: string
  detailPath: string
  page: RowPage
  access: AccessBlock
  connection: {
    scope?: string
    state?: string | null
    connect_path?: string | null
    catalog_slug?: string | null
    catalog_name?: string | null
  } | null
  section: SectionInfo
  usedBy?: AgentRef[] | null
  parentKey?: string
  parentId?: string
}

export type ViewId = 'data' | 'files' | 'memory' | 'skills' | 'plugins' | 'connections'

export type Surface = 'library' | 'plugins'

export const IN_STACK = 'in_stack'
export const AVAILABLE = 'available'

export function sectionInfo(section: LibrarySection): SectionInfo {
  return {
    key: section.key,
    tab: section.tab,
    label: section.label,
    kind: section.kind ?? '',
    glyph: section.glyph ?? '',
    hint: SECTION_HINTS[section.key] ?? section.hint ?? '',
    band_link: section.band_link ?? null,
  }
}

export function entriesOf(section: LibrarySection): Entry[] {
  const info = sectionInfo(section)
  return section.rows.map((row) => ({
    key: row.key,
    id: row.id,
    kind: row.kind,
    name: row.name,
    description: row.description ?? '',
    detailPath: row.detail_path,
    page: row.page as RowPage,
    access: row.access as AccessBlock,
    connection: (row.connection as Entry['connection']) ?? null,
    section: info,
    usedBy: row.used_by ?? null,
  }))
}

export function childKey(folderKey: string, fileId: string): string {
  return `${folderKey}>${fileId}`
}

export function childEntries(folder: Entry, files: FolderFile[]): Entry[] {
  return files.map((file) => ({
    key: childKey(folder.key, file.id),
    id: file.id,
    kind: 'file',
    name: file.name,
    description: '',
    detailPath: file.detail_path,
    page: file.page as RowPage,
    access: {},
    connection: null,
    section: folder.section,
    usedBy: folder.usedBy ?? null,
    parentKey: folder.key,
    parentId: folder.id,
  }))
}

export const isFolder = (entry: Entry) => entry.page.is_folder
export const isChild = (entry: Entry) => entry.parentKey !== undefined
export const isMovable = (entry: Entry) =>
  Boolean(entry.page.share_type && entry.page.file_kind && !entry.page.is_folder)
export const isPairTarget = (entry: Entry) =>
  isMovable(entry) &&
  !isChild(entry) &&
  (entry.page.ownership === 'mine' || entry.page.ownership === 'shared_by_me')
export const fileIdOf = (entry: Entry) => entry.page.file_id
export const sourceIdOf = (entry: Entry) => (isChild(entry) ? (entry.parentId ?? '') : entry.id)

export function signInState(entry: Entry): SignInState | null {
  const { connection } = entry
  if (connection?.scope !== 'per_user') return null
  if (connection.state === 'connected') return 'connected'
  return connection.state === 'expired' ? 'expired' : 'needed'
}
