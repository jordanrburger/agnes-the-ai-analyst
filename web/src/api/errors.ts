// Shared error handling for every openapi-fetch call. Moved here from the
// knowledge-digests pilot (`features/knowledge-digests/api.ts`) once a
// second feature (data-package detail) needed the same thing, plus one
// addition the pilot did not need: `ApiError` carries the HTTP status, so a
// caller — `DetailPage` in particular — can tell "not found" apart from any
// other failure without re-parsing the response.

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
    this.name = 'ApiError'
  }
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
    throw new ApiError(errorDetail(error, response), response.status)
  }
  return data as T
}
