// Shared error handling for every openapi-fetch call. Moved here from the
// knowledge-digests pilot (`features/knowledge-digests/api.ts`) once a
// second feature (data-package detail) needed the same thing, plus one
// addition the pilot did not need: `ApiError` carries the HTTP status, so a
// caller — `DetailPage` in particular — can tell "not found" apart from any
// other failure without re-parsing the response.

export interface FieldError {
  field: string
  message: string
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly fieldErrors: readonly FieldError[] = [],
    readonly detail?: unknown,
    readonly body?: unknown,
    readonly code?: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export function rawDetail(error: unknown): unknown {
  if (!error || typeof error !== 'object' || !('detail' in error)) return undefined
  return (error as { detail: unknown }).detail
}

export function errorCode(error: unknown): string | undefined {
  if (!error || typeof error !== 'object' || !('error' in error)) return undefined
  const code = (error as { error: unknown }).error
  return typeof code === 'string' ? code : undefined
}

export function fieldErrors(error: unknown): FieldError[] {
  if (!error || typeof error !== 'object' || !('detail' in error)) return []
  const detail = (error as { detail: unknown }).detail
  if (!Array.isArray(detail)) return []
  return detail.flatMap((item) => {
    if (!item || typeof item !== 'object') return []
    const { loc, msg } = item as { loc?: unknown; msg?: unknown }
    if (!Array.isArray(loc) || typeof msg !== 'string') return []
    const field = loc[loc.length - 1]
    return typeof field === 'string' ? [{ field, message: msg }] : []
  })
}

// Mirrors the legacy pages' `detail` extraction: FastAPI's {detail} first,
// then the HTTP status, so a toast or a failed-state message reads
// "Save failed: <detail>" exactly as before.
export function errorDetail(error: unknown, response?: Response): string {
  if (error && typeof error === 'object' && 'detail' in error) {
    const d = (error as { detail: unknown }).detail
    if (typeof d === 'string') return d
    return JSON.stringify(d)
  }
  if (response) return `HTTP ${response.status}`
  return error instanceof Error ? error.message : String(error)
}

export async function unwrap<T>(
  p: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok) {
    throw new ApiError(
      errorDetail(error, response),
      response.status,
      fieldErrors(error),
      rawDetail(error),
      error,
      errorCode(error),
    )
  }
  return data as T
}

export function irreversible<T>(
  p: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  return unwrap(p)
}
