import type { CollectionRow } from './types'

export const DOCUMENT_SOURCES = {
  google_drive_documents: {
    name: 'Google Drive with reader access',
    description: 'Each reader sees only what Google Drive allows them to access',
  },
  confluence: {
    name: 'Confluence Cloud',
    description: 'Pages and attachments from selected spaces',
  },
  domino: {
    name: 'HCL Domino (Lotus Notes)',
    description: 'Documents and attachments from a Domino view',
  },
  sharepoint_documents: {
    name: 'SharePoint with reader access',
    description: 'One confirmed folder, with access checked for each reader',
  },
} as const

export type DocumentSourceType = keyof typeof DOCUMENT_SOURCES

export function isDocumentSource(value: string): value is DocumentSourceType {
  return Object.hasOwn(DOCUMENT_SOURCES, value)
}

interface Field {
  key: string
  label: string
  hint?: string
  optional?: boolean
}

export const CONFLUENCE_DOWNLOAD_HOSTS = {
  key: 'download_hosts',
  label: 'Attachment download hosts',
  optional: true,
  hint: 'Enter exact HTTPS hostnames separated by commas or spaces, such as media.example.com. Leave out schemes, paths, ports and wildcards.',
}

export const DOCUMENT_FIELDS: Record<DocumentSourceType, readonly Field[]> = {
  google_drive_documents: [
    {
      key: 'root_id',
      label: 'Drive folder',
      optional: true,
      hint: 'Paste a folder link or ID, or leave empty to use the whole shared drive.',
    },
    {
      key: 'drive_id',
      label: 'Shared drive ID',
      hint: 'Enter the drive ID when connecting a shared drive.',
      optional: true,
    },
    {
      key: 'client_id',
      label: 'Google OAuth client ID',
      hint: 'Use the client ID configured for delegated Drive access.',
    },
  ],
  confluence: [
    {
      key: 'site_url',
      label: 'Confluence site URL',
      hint: 'For example, https://your-site.atlassian.net.',
    },
    {
      key: 'space_ids',
      label: 'Space IDs',
      hint: 'Use each numeric ID from the space details or its space settings URL, separated by commas.',
    },
    CONFLUENCE_DOWNLOAD_HOSTS,
  ],
  domino: [
    {
      key: 'origin',
      label: 'Domino REST API origin',
      hint: 'Enter the HTTPS address, including the port if required.',
    },
    {
      key: 'data_source',
      label: 'Database scope',
      hint: 'Use the scope name published by your Domino administrator.',
    },
    { key: 'view', label: 'View name' },
    { key: 'form', label: 'Form name' },
    {
      key: 'mode',
      label: 'Read mode',
      hint: 'Use the read mode published for this form in the Domino REST schema.',
    },
    { key: 'title_field', label: 'Title field' },
    { key: 'body_field', label: 'Body field' },
  ],
  sharepoint_documents: [
    { key: 'sharepoint_connection_id', label: 'SharePoint connection' },
    { key: 'source_scope_id', label: 'Confirmed folder' },
    {
      key: 'site_host',
      label: 'SharePoint site host',
      hint: 'Copy the hostname ending in .sharepoint.com from the selected folder’s address, such as example.sharepoint.com.',
    },
    {
      key: 'client_id',
      label: 'Microsoft Entra application ID',
      hint: 'Use the application (client) ID of the Entra app that readers consent to.',
    },
  ],
}

const EXACT_DOWNLOAD_HOST =
  /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$/

export const DOWNLOAD_HOSTS_ERROR = 'Enter up to 50 exact hostnames separated by commas or spaces.'

export function parseConfluenceDownloadHosts(value: string): string[] | null {
  if (!value.trim()) return []
  const hosts = [
    ...new Set(
      value
        .toLowerCase()
        .split(/[,\s]+/)
        .filter(Boolean),
    ),
  ]
  return hosts.length === 0 ||
    hosts.length > 50 ||
    hosts.some((host) => host.length > 253 || !EXACT_DOWNLOAD_HOST.test(host))
    ? null
    : hosts
}

export function confluenceDownloadHostsText(value: unknown): string {
  return Array.isArray(value) ? value.filter((host) => typeof host === 'string').join(', ') : ''
}

export function updateConfluenceDownloadHosts(config: Record<string, unknown>, hosts: string[]) {
  const updated = { ...config }
  if (hosts.length) updated.download_hosts = hosts
  else delete updated.download_hosts
  return updated
}

export function isEntraGuid(value: string): boolean {
  return /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(value.trim())
}

export function isSharePointFolderField(key: string): boolean {
  return key === 'sharepoint_connection_id' || key === 'source_scope_id'
}

export const PREPARATION_PROFILES = [
  { value: 'default', label: 'Standard' },
  { value: 'docling-cpu', label: 'Docling on CPU' },
] as const

export const LEGACY_GPU_PREPARATION = 'docling-cuda'

export function configuredPreparationProfile(value: unknown) {
  const activeValue = value === LEGACY_GPU_PREPARATION ? 'docling-cpu' : value
  return PREPARATION_PROFILES.find((profile) => profile.value === activeValue)
}

export function preparationProfile(value: unknown) {
  return configuredPreparationProfile(value) ?? PREPARATION_PROFILES[0]
}

export const DOCUMENT_SCHEDULES = [
  { value: 'manual', label: 'Manually' },
  { value: 'every 2m', label: 'Every 2 minutes' },
  { value: 'every 5m', label: 'Every 5 minutes' },
  { value: 'every 15m', label: 'Every 15 minutes' },
  { value: 'every 1h', label: 'Every hour' },
]

export interface DocumentDraft {
  name: string
  collection_id: string
  fields: Record<string, string>
}

export const emptyDocumentDraft: DocumentDraft = { name: '', collection_id: '', fields: {} }

export function documentDraftDestinationOptions(collections: readonly CollectionRow[]) {
  return collections
    .filter(({ source }) => !source)
    .map(({ id, name }) => ({ value: id, label: name }))
}

function driveFolder(value: string): string {
  if (!value.startsWith('https://')) return value
  try {
    const url = new URL(value)
    if (url.origin === 'https://drive.google.com')
      return url.pathname.match(/\/folders\/([\w-]+)\/?$/)?.[1] ?? ''
  } catch {
    return ''
  }
  return ''
}

export function documentDraftErrors(
  kind: DocumentSourceType,
  draft: DocumentDraft,
  destinations?: readonly { value: string }[],
) {
  const errors: Record<string, string> = {}
  if (!draft.name.trim()) errors.name = 'Enter a connection name.'
  if (!draft.collection_id) errors.collection_id = 'Choose a destination collection.'
  else if (destinations && !destinations.some(({ value }) => value === draft.collection_id))
    errors.collection_id =
      'The selected collection is no longer available. Choose another collection.'
  const profile = draft.fields.preparation_profile
  if (profile && !configuredPreparationProfile(profile))
    errors.preparation_profile = 'Choose Standard or Docling on CPU.'
  for (const field of DOCUMENT_FIELDS[kind]) {
    const value = (draft.fields[field.key] || '').trim()
    if (!field.optional && !value) {
      if (field.key === 'sharepoint_connection_id')
        errors.sharepoint_connection_id = 'Choose a SharePoint connection.'
      else if (field.key === 'source_scope_id')
        errors.source_scope_id = 'Choose a confirmed folder.'
      else if (field.key === 'site_host') errors.site_host = 'Enter the SharePoint site host.'
      else if (kind === 'sharepoint_documents' && field.key === 'client_id')
        errors.client_id = 'Enter the Microsoft Entra application ID.'
      else errors[field.key] = `Enter the ${field.label.toLowerCase()}.`
    } else if (field.key === 'root_id' && value && !/^[\w-]{1,256}$/.test(driveFolder(value)))
      errors.root_id = 'Use a Google Drive folder link or ID.'
    else if (field.key === 'drive_id' && value && !/^[\w-]{1,256}$/.test(value))
      errors.drive_id = 'Enter a shared drive ID.'
    else if (field.key === 'space_ids' && !/^\d{1,32}(?:[\s,]+\d{1,32})*$/.test(value))
      errors.space_ids = 'Enter numeric space IDs separated by commas.'
    else if (field.key === 'download_hosts' && !parseConfluenceDownloadHosts(value))
      errors.download_hosts = DOWNLOAD_HOSTS_ERROR
    else if (
      field.key === 'site_url' &&
      !/^https:\/\/[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net\/?$/.test(value)
    )
      errors.site_url = 'Enter the HTTPS address of your Atlassian site.'
    else if (field.key === 'origin' && value) {
      try {
        const url = new URL(value)
        if (url.protocol !== 'https:' || url.origin !== value.replace(/\/$/, ''))
          errors.origin = 'Enter the HTTPS origin without a path, password or query.'
      } catch {
        errors.origin = 'Enter a valid HTTPS origin.'
      }
    }
  }
  if (kind === 'sharepoint_documents') {
    const host = draft.fields.site_host?.trim()
    const client = draft.fields.client_id?.trim()
    if (host && !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sharepoint\.com$/i.test(host))
      errors.site_host = 'Enter a host such as example.sharepoint.com.'
    if (client && !isEntraGuid(client))
      errors.client_id = 'Enter the application (client) ID as a GUID.'
  }
  if (
    kind === 'google_drive_documents' &&
    !draft.fields.root_id?.trim() &&
    !draft.fields.drive_id?.trim()
  )
    errors.root_id = 'Choose a Drive folder or enter a shared drive ID.'
  return errors
}

export function draftSettings(kind: DocumentSourceType, draft: DocumentDraft) {
  const config: Record<string, string | string[]> = { collection_id: draft.collection_id.trim() }
  for (const field of DOCUMENT_FIELDS[kind]) {
    const value = (draft.fields[field.key] || '').trim()
    if (!value) continue
    if (field.key === 'download_hosts') {
      const hosts = parseConfluenceDownloadHosts(value)
      if (hosts?.length) config.download_hosts = hosts
      continue
    }
    config[field.key] =
      field.key === 'root_id'
        ? driveFolder(value)
        : field.key === 'space_ids'
          ? [...new Set(value.split(/[,\s]+/).filter(Boolean))]
          : field.key === 'site_host'
            ? value.toLowerCase()
            : value
  }
  const profile = configuredPreparationProfile(draft.fields.preparation_profile)
  if (profile && profile.value !== 'default') config.preparation_profile = profile.value
  if (draft.fields.schedule && draft.fields.schedule !== 'manual')
    config.schedule = draft.fields.schedule
  return { name: draft.name.trim(), source_type: kind, config }
}
