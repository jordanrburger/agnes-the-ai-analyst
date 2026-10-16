import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type GuardrailThresholds = components['schemas']['GuardrailThresholds']
export type PackagePreview = components['schemas']['app__api__store__PreviewResponse']
export type PreviewComponent = components['schemas']['PreviewComponent']
export type DryRun = components['schemas']['DryRunResponse']
export type CreatedEntity = components['schemas']['StoreEntityResponse']

type Fields = Record<string, string | File | File[] | undefined>

/**
 * A multipart body from the fields that carry a value.
 *
 * - An empty string or `undefined` is left out, so the server default applies.
 * - A `File[]` appends one part per file under the same key.
 */
export function formBody(fields: Fields): FormData {
  const form = new FormData()
  for (const [key, value] of Object.entries(fields)) {
    if (value === undefined || value === '') continue
    if (Array.isArray(value)) for (const file of value) form.append(key, file)
    else form.append(key, value)
  }
  return form
}

/** The form values the preview checks instead of the ZIP's own. */
export interface Checked {
  name?: string
  category?: string
}

export interface Upload {
  file: File
  type: string
  name: string
  title: string
  description: string
  tagline: string
  category: string
  videoUrl: string
  photo: File | null
  docs: File[]
  publisherKind?: string
}

/**
 * The store upload endpoints.
 *
 * - Each POST is multipart: the typed `body` satisfies the schema, `bodySerializer` sends the real parts.
 */
export function storeUploadApi(api: ApiClient) {
  const dryrun = (file: File, type: string, description: string, lintOnly: boolean) => {
    const fields = { file, type, description, lint_only: lintOnly ? 'true' : undefined }
    return unwrap(
      api.POST('/api/store/entities/dryrun', {
        body: { file: '', type, lint_only: lintOnly },
        bodySerializer: () => formBody(fields),
      }),
    )
  }
  return {
    guardrails: (): Promise<GuardrailThresholds> => unwrap(api.GET('/api/store/guardrails')),
    categories: (): Promise<string[]> => unwrap(api.GET('/api/store/categories')),
    preview: (file: File, type: string, meta: Checked = {}): Promise<PackagePreview> =>
      unwrap(
        api.POST('/api/store/entities/preview', {
          body: { file: '', type },
          bodySerializer: () => formBody({ file, type, ...meta }),
        }),
      ),
    lint: (file: File, type: string, description: string): Promise<DryRun> =>
      dryrun(file, type, description, true),
    review: (file: File, type: string, description: string): Promise<DryRun> =>
      dryrun(file, type, description, false),
    create: (upload: Upload): Promise<CreatedEntity> =>
      unwrap(
        api.POST('/api/store/entities', {
          body: { file: '', type: upload.type, access: '', publisher_kind: '', docs: [] },
          bodySerializer: () =>
            formBody({
              file: upload.file,
              type: upload.type,
              name: upload.name,
              description: upload.description,
              title: upload.title,
              tagline: upload.tagline,
              category: upload.category,
              video_url: upload.videoUrl,
              photo: upload.photo ?? undefined,
              docs: upload.docs,
              publisher_kind: upload.publisherKind,
            }),
        }),
      ),
  }
}
