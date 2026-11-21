import type { ImportMode, PlanRequest } from './api'

export class UploadError extends Error {}

export interface Upload {
  request: PlanRequest
  source?: string
}

export function uploadRequest(name: string, text: string, mode: ImportMode, now: Date): Upload {
  const generated_at = now.toISOString()
  if (name.toLowerCase().endsWith('.csv')) return { request: { mode, generated_at, csv: text } }
  let data: unknown
  try {
    data = JSON.parse(text)
  } catch {
    throw new UploadError(`${name} is not valid JSON.`)
  }
  if (Array.isArray(data)) return { request: { mode, generated_at, rows: data } }
  if (data && typeof data === 'object' && Array.isArray((data as { rows?: unknown }).rows)) {
    const {
      rows,
      generated_at: stamp,
      source,
    } = data as {
      rows: unknown[]
      generated_at?: unknown
      source?: unknown
    }
    return {
      request: { mode, generated_at: typeof stamp === 'string' ? stamp : generated_at, rows },
      source: typeof source === 'string' ? source : undefined,
    }
  }
  throw new UploadError('The JSON file must be a list of rows or an object with a rows list.')
}
