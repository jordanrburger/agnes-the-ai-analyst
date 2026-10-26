import type { Entry, LibraryRow, RowPage, SectionInfo } from './types'

export const SECTION: SectionInfo = {
  key: 'files',
  tab: 'knowledge',
  label: 'Files',
  kind: 'library',
  glyph: 'library',
  hint: '',
  band_link: null,
}

export function page(overrides: Partial<RowPage> = {}): RowPage {
  return {
    type_key: 'files',
    tab: 'knowledge',
    type_label: 'Collection',
    glyph: 'doc',
    origin: 'uploaded',
    origin_label: 'Uploaded',
    added_iso: null,
    owner_label: 'You',
    ownership: 'mine',
    visibility: 'private',
    visibility_label: 'Private',
    meta_text: '',
    shareable: true,
    share_type: 'collection',
    requirement: 'optional',
    requirement_label: 'Optional',
    tags: [],
    marketplace_key: '',
    marketplace_label: '',
    marketplace_builtin: false,
    trust_level: '',
    verified: false,
    publisher_kind: '',
    usage: null,
    usage_text: '',
    stack_state: 'available',
    stack_pill: 'Agents can use this',
    stack_action: 'Add to my agents',
    stack_undo: 'Remove',
    stack_title: 'Not added yet',
    stack_locked: false,
    is_folder: false,
    file_count: 0,
    children_hidden: 0,
    slug: '',
    parent_id: '',
    file_id: 'f1',
    file_name: 'report.pdf',
    file_kind: 'pdf',
    file_format: 'PDF',
    format_keys: [],
    ingest_label: '',
    own_description: '',
    status_label: '',
    entity_client: [],
    entity_industry: [],
    entity_offering: [],
    entity_doctype: [],
    match_terms: '',
    ...overrides,
  } as RowPage
}

export function entry(
  id: string,
  overrides: Partial<RowPage> = {},
  rest: Partial<Entry> = {},
): Entry {
  return {
    key: `files:${id}`,
    id,
    kind: 'files',
    name: `File ${id}`,
    description: '',
    detailPath: `/library/${id}`,
    page: page(overrides),
    access: {
      actions: {
        add: { available: true, reason: null, label: 'Add to my agents' },
        remove: { available: false, reason: 'not_member', label: null },
      },
    },
    connection: null,
    section: SECTION,
    ...rest,
  }
}

export function row(id: string, overrides: Partial<RowPage> = {}): LibraryRow {
  const e = entry(id, overrides)
  return {
    key: e.key,
    kind: e.kind,
    id,
    backing: {},
    name: e.name,
    description: '',
    owner: {},
    sharing: {},
    access: e.access as unknown as LibraryRow['access'],
    detail_path: e.detailPath,
    page: e.page,
  }
}
