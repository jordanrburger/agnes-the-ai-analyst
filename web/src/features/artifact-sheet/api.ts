import { ApiError, errorDetail, fieldErrors, rawDetail } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'

type Schemas = components['schemas']

export type SheetTab = Schemas['SheetTab']
export type SheetState = Schemas['SheetDraftOut']
export type ChangedCell = Schemas['SheetChangedCell']
export type SheetChanges = Schemas['SheetChanges']
export type ImportErrorCell = Schemas['SheetErrorCell']
export type ImportReport = Schemas['SheetImportReport']
export type SheetCreated = Schemas['SheetCreated']
export type SheetImported = Schemas['SheetImported']
export type SheetDraftMoved = Schemas['SheetDraftMoved']
export type SheetPublished = Schemas['SheetPublished']
export type ApplyResult = Schemas['SheetApplied']

export interface SheetWorkbook {
  bytes: Uint8Array
  revision: number
  generation: number
  engineVersion: string
}

export interface ApplyBody {
  base_revision: number
  generation: number
  engine_version: string
  mutation_id: string
  diffs: string
}

export type Fetcher = (input: string, init?: RequestInit) => Promise<Response>

const REQUEST_TIMEOUT_MS = 30_000

export const sheetEditorPath = (artifactId: string) =>
  `/artifacts/sheet/${encodeURIComponent(artifactId)}`

const sheetPath = (artifactId: string, rest = '') =>
  `/api/artifacts/${encodeURIComponent(artifactId)}/sheet${rest}`

export const draftXlsxUrl = (artifactId: string) => sheetPath(artifactId, '/workbook?format=xlsx')

export function sheetErrorCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const code = (detail as { error: unknown }).error
    if (typeof code === 'string') return code
  }
  return error.code
}

export function sheetErrorDetail(error: unknown): Record<string, unknown> {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    return error.detail as Record<string, unknown>
  }
  return {}
}

export function isNetworkFailure(error: unknown): boolean {
  return !(error instanceof ApiError)
}

export function toBase64(bytes: Uint8Array): string {
  let text = ''
  for (let i = 0; i < bytes.length; i += 0x8000) {
    text += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  }
  return btoa(text)
}

export function fromBase64(text: string): Uint8Array {
  const raw = atob(text)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i)
  return out
}

async function failure(response: Response, deadline: Promise<never>): Promise<ApiError> {
  let body: unknown
  try {
    body = await Promise.race([response.json(), deadline])
  } catch (error) {
    if (error instanceof RequestTimedOut) throw error
    body = undefined
  }
  const detail = rawDetail(body)
  const code =
    detail && typeof detail === 'object' && 'error' in detail
      ? String((detail as { error: unknown }).error)
      : undefined
  return new ApiError(
    errorDetail(body, response),
    response.status,
    fieldErrors(body),
    detail,
    body,
    code,
  )
}

class RequestTimedOut extends TypeError {
  constructor() {
    super('The request timed out.')
    this.name = 'RequestTimedOut'
  }
}

function numberHeader(response: Response, name: string): number {
  const value = Number(response.headers.get(name))
  if (!Number.isInteger(value) || value < 1) {
    throw new ApiError(`The server did not send ${name}.`, 502, [], { error: 'sheet_bad_headers' })
  }
  return value
}

export function sheetApi(csrfToken: string, fetcher: Fetcher = sessionFetch) {
  const request = async <T>(
    url: string,
    init: RequestInit,
    read: (response: Response) => Promise<T>,
  ): Promise<T> => {
    const controller = new AbortController()
    const deadline = new Promise<never>((_resolve, reject) => {
      controller.signal.addEventListener('abort', () => reject(new RequestTimedOut()))
    })
    deadline.catch(() => undefined)
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS)
    try {
      let response: Response
      try {
        response = await Promise.race([
          fetcher(url, {
            credentials: 'include',
            ...init,
            headers: { 'X-CSRF-Token': csrfToken, ...(init.headers ?? {}) },
            signal: controller.signal,
          }),
          deadline,
        ])
      } catch {
        throw new TypeError(
          controller.signal.aborted ? 'The request timed out.' : 'The network request failed.',
        )
      }
      if (!response.ok) throw await failure(response, deadline)
      try {
        return await Promise.race([read(response), deadline])
      } catch (error) {
        if (error instanceof ApiError) throw error
        throw new TypeError(
          controller.signal.aborted ? 'The request timed out.' : 'The network request failed.',
          { cause: error },
        )
      }
    } finally {
      clearTimeout(timer)
    }
  }
  const json = <T>(url: string, init: RequestInit = {}): Promise<T> =>
    request(
      url,
      { ...init, headers: { Accept: 'application/json', ...(init.headers ?? {}) } },
      async (response) => (await response.json()) as T,
    )
  const post = <T>(url: string, body: unknown) =>
    json<T>(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  return {
    state: (artifactId: string) => json<SheetState>(sheetPath(artifactId)),
    workbook: (artifactId: string): Promise<SheetWorkbook> =>
      request(
        sheetPath(artifactId, '/workbook?format=native'),
        { headers: { Accept: 'application/octet-stream' } },
        async (response) => {
          const revision = numberHeader(response, 'X-Sheet-Revision')
          const generation = numberHeader(response, 'X-Sheet-Generation')
          const engineVersion = response.headers.get('X-Sheet-Engine-Version') ?? ''
          const bytes = new Uint8Array(await response.arrayBuffer())
          return { bytes, revision, generation, engineVersion }
        },
      ),
    apply: (artifactId: string, body: ApplyBody) =>
      post<ApplyResult>(sheetPath(artifactId, '/apply'), body),
    changes: (artifactId: string, since: number, generation: number) =>
      json<SheetChanges>(
        sheetPath(
          artifactId,
          `/changes?since=${encodeURIComponent(String(since))}&generation=${encodeURIComponent(String(generation))}`,
        ),
      ),
    importXlsx: (
      artifactId: string,
      file: File,
      at: { expectedRevision: number; generation: number },
    ) => {
      const form = new FormData()
      form.append('file', file)
      form.append('expected_revision', String(at.expectedRevision))
      form.append('generation', String(at.generation))
      return json<SheetImported>(sheetPath(artifactId, '/import'), { method: 'POST', body: form })
    },
    reset: (
      artifactId: string,
      body: { to_version: number; expected_revision: number; generation: number },
    ) => post<SheetDraftMoved>(sheetPath(artifactId, '/reset'), body),
    rebase: (artifactId: string, body: { expected_revision: number; generation: number }) =>
      post<SheetDraftMoved>(sheetPath(artifactId, '/rebase'), body),
    publish: (artifactId: string, body: { expected_revision: number; generation: number }) =>
      post<SheetPublished>(sheetPath(artifactId, '/publish'), body),
    create: (title: string, file: File | null) => {
      const form = new FormData()
      form.append('title', title)
      if (file) form.append('file', file)
      return json<SheetCreated>('/api/artifacts/sheets', { method: 'POST', body: form })
    },
  }
}

export type SheetApi = ReturnType<typeof sheetApi>
