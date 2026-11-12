import { ApiError } from '../../api/errors'
import { humanizeName, listingPath, uploadError } from '../store-upload/model'
import type { FormField, FormValues } from '../../patterns/FormPage'
import type { FleaEdit, FleaEditSave } from './api'

const MB = 1024 * 1024

const MESSAGES: Record<string, string> = {
  prior_version_pending:
    'A previous edit is still under review. Wait for the verdict before saving.',
  type_locked:
    'Cannot change the entity type. Upload a new entity if you need a different form factor.',
  conflict_global_suffix: "That name conflicts with another user's plugin slug.",
  invalid_name_format: 'Name must be lowercase letters / digits / hyphens, starting with a letter.',
}

const str = (values: FormValues, name: string): string => {
  const value = values[name]
  return typeof value === 'string' ? value.trim() : ''
}

const file = (values: FormValues, name: string): File | null => {
  const value = values[name]
  return value instanceof File ? value : null
}

export function editValues(entity: FleaEdit): FormValues {
  return {
    title: entity.title,
    name: entity.name,
    tagline: entity.tagline,
    description: entity.description,
    category: entity.category,
    video_url: entity.video_url,
    photo: null,
    file: null,
  }
}

export function toSave(entity: FleaEdit, values: FormValues): FleaEditSave {
  const name = str(values, 'name')
  return {
    name: name === entity.name ? '' : name,
    title: str(values, 'title') || humanizeName(name || entity.name, entity.title_acronyms),
    tagline: str(values, 'tagline'),
    description: typeof values.description === 'string' ? values.description : '',
    category: str(values, 'category'),
    videoUrl: str(values, 'video_url'),
    photo: file(values, 'photo'),
    bundle: file(values, 'file'),
  }
}

export function editFields(entity: FleaEdit): FormField[] {
  const next = entity.version_no + 1
  const hash = entity.version ? entity.version.slice(0, 12) : '—'
  return [
    {
      kind: 'text',
      name: 'title',
      label: 'Title',
      maxLength: 100,
      help: (values) =>
        str(values, 'title')
          ? 'Human-friendly name shown on marketplace cards.'
          : `Human-friendly name shown on marketplace cards. Left empty, it is “${humanizeName(str(values, 'name') || entity.name, entity.title_acronyms)}”.`,
    },
    {
      kind: 'text',
      name: 'name',
      label: 'Display name',
      pattern: {
        regex: '^[a-z][a-z0-9-]{0,63}$',
        message: 'Lowercase letters, digits and hyphens, starting with a letter.',
      },
      help: "Changing the name renames the plugin slug for existing installers. They'll see the plugin renamed on their next sync and may need to re-add it to their stack.",
    },
    {
      kind: 'readonly',
      name: 'invocation',
      label: 'Invoked as',
      value: (values) => listingPath(str(values, 'name'), entity.owner_username),
    },
    {
      kind: 'text',
      name: 'tagline',
      label: 'Short description (optional)',
      maxLength: 200,
      placeholder: 'One-line summary shown alongside the entity name',
    },
    { kind: 'multiline', name: 'description', label: 'Description', maxLength: 1000 },
    {
      kind: 'select',
      name: 'category',
      label: 'Category',
      options: [
        { value: '', label: '— none —' },
        ...entity.categories.map((category) => ({ value: category, label: category })),
      ],
    },
    { kind: 'text', name: 'video_url', label: 'Video URL (optional)', placeholder: 'https://...' },
    {
      kind: 'file',
      name: 'photo',
      label: 'Cover photo',
      accept: { 'image/jpeg': ['.jpg', '.jpeg'], 'image/png': ['.png'], 'image/webp': ['.webp'] },
      maxSize: 5 * MB,
      current: entity.has_photo ? 'a photo is set; choosing one replaces it' : undefined,
    },
    {
      kind: 'file',
      name: 'file',
      label: 'Upload new version (optional)',
      accept: { 'application/zip': ['.zip', '.skill'] },
      maxSize: 50 * MB,
      help: `Current version: v${entity.version_no} (${hash}). Skip to update only the metadata above. Uploading creates v${next} and re-runs guardrails. Prior versions remain on disk and can be restored from the detail page's Versions section.`,
    },
  ]
}

type Bag = Record<string, unknown>
const isBag = (value: unknown): value is Bag =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export function editError(error: unknown): string {
  if (error instanceof ApiError && isBag(error.detail)) {
    const code = typeof error.detail.code === 'string' ? error.detail.code : ''
    const known = MESSAGES[code]
    if (known) return known
    if (code === 'validation_failed' || code === 'security_blocked')
      return uploadError(error)
        .replace(
          'Bundle needs fixing before it can be submitted.',
          'New version needs fixing before it can be saved.',
        )
        .replace('Upload blocked:', 'Save blocked:')
        .replace('in the bundle.', 'in the new bundle.')
        .replace('Nothing was uploaded.', 'The previous version is still live.')
  }
  const plain =
    error instanceof ApiError && typeof error.detail === 'string'
      ? MESSAGES[error.detail]
      : undefined
  if (plain) return plain
  return uploadError(error).replace(/^Upload failed/, 'Save failed')
}
