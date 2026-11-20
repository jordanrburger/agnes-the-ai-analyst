import { ApiError } from '../../api/errors'
import { formatBytes } from '../../patterns'

export const ENV_NOTE = 'Put secrets in Variables & secrets, not in code'

export type SkipReason = 'node_modules' | 'git' | 'system' | 'env' | 'too_large'

export interface UploadLimits {
  file: number
  total: number
  count: number
}

export interface UploadItem {
  path: string
  size: number
  file: File
}

export interface PlannedRow {
  path: string
  size: number
  kind: 'new' | 'replaces'
}

export interface SkippedItem {
  path: string
  reason: SkipReason
}

export const SKIP_TEXT: Record<SkipReason, string> = {
  node_modules: 'Dependencies are installed when the app starts',
  git: 'Git bookkeeping is not part of the app',
  system: 'A file the operating system made',
  env: '.env files are not added',
  too_large: 'Over the upload limit',
}

const SYSTEM_FILES = new Set(['.ds_store', 'thumbs.db'])

function skipReason(segments: string[]): Exclude<SkipReason, 'too_large'> | null {
  if (segments.includes('node_modules')) return 'node_modules'
  if (segments.includes('.git')) return 'git'
  const name = (segments[segments.length - 1] ?? '').toLowerCase()
  if (name === '.env' || name.startsWith('.env.')) return 'env'
  if (SYSTEM_FILES.has(name)) return 'system'
  return null
}

export function joinPath(target: string, path: string): string {
  const clean = path.replace(/^\/+/, '')
  const base = target.replace(/\/+$/, '')
  return base ? `${base}/${clean}` : clean
}

export function planUpload<T extends { path: string; size: number }>(
  target: string,
  items: T[],
  existing: ReadonlySet<string>,
  limits: UploadLimits,
): { rows: (T & PlannedRow)[]; skipped: SkippedItem[] } {
  const rows: (T & PlannedRow)[] = []
  const skipped: SkippedItem[] = []
  let total = 0
  for (const item of items) {
    const path = joinPath(target, item.path)
    const reason =
      skipReason(path.split('/')) ??
      (item.size > limits.file || total + item.size > limits.total || rows.length >= limits.count
        ? 'too_large'
        : null)
    if (reason) {
      skipped.push({ path, reason })
      continue
    }
    total += item.size
    rows.push({ ...item, path, kind: existing.has(path) ? 'replaces' : 'new' })
  }
  return { rows, skipped }
}

function readFile(entry: FileSystemFileEntry): Promise<File> {
  return new Promise((resolve, reject) => entry.file(resolve, reject))
}

async function readAll(reader: FileSystemDirectoryReader): Promise<FileSystemEntry[]> {
  const all: FileSystemEntry[] = []
  for (;;) {
    const batch = await new Promise<FileSystemEntry[]>((resolve, reject) =>
      reader.readEntries(resolve, reject),
    )
    if (batch.length === 0) return all
    all.push(...batch)
  }
}

async function walk(entry: FileSystemEntry, prefix: string, out: UploadItem[]): Promise<void> {
  const path = `${prefix}${entry.name}`
  if (entry.isFile) {
    const file = await readFile(entry as FileSystemFileEntry)
    out.push({ path, size: file.size, file })
    return
  }
  if (!entry.isDirectory) return
  if (entry.name === 'node_modules' || entry.name === '.git') return
  for (const child of await readAll((entry as FileSystemDirectoryEntry).createReader()))
    await walk(child, `${path}/`, out)
}

export async function collectDropped(data: DataTransfer): Promise<UploadItem[]> {
  const entries = Array.from(data.items ?? [])
    .filter((item) => item.kind === 'file')
    .map((item) => item.webkitGetAsEntry?.() ?? null)
  const out: UploadItem[] = []
  if (entries.length > 0 && entries.every((entry) => entry !== null)) {
    for (const entry of entries) if (entry) await walk(entry, '', out)
    return out
  }
  return Array.from(data.files).map((file) => ({ path: file.name, size: file.size, file }))
}

export function fromPicked(files: File[]): UploadItem[] {
  return files.map((file) => {
    const relative = (file as File & { webkitRelativePath?: string }).webkitRelativePath
    return { path: relative || file.name, size: file.size, file }
  })
}

export function pickFiles(directory: boolean): Promise<UploadItem[]> {
  return new Promise((resolve) => {
    const input = document.createElement('input')
    input.type = 'file'
    if (directory) input.setAttribute('webkitdirectory', '')
    else input.multiple = true
    input.addEventListener('change', () => resolve(fromPicked(Array.from(input.files ?? []))))
    input.addEventListener('cancel', () => resolve([]))
    input.click()
  })
}

export function describeCommitError(error: unknown, fallback: (e: unknown) => string): string {
  if (error instanceof ApiError) {
    if (error.detail === 'env_file_refused') return ENV_NOTE
    if (error.detail === 'upload_too_large') {
      const body = error.body as { limit?: unknown; field?: unknown } | undefined
      const limit = typeof body?.limit === 'number' ? ` (${formatBytes(body.limit)})` : ''
      const what =
        body?.field === 'file'
          ? 'A file is'
          : body?.field === 'files'
            ? 'There are too many files'
            : 'The upload is'
      return body?.field === 'files'
        ? `Too many files in one upload${limit}`
        : `${what} over the upload limit${limit}`
    }
    if (error.detail === 'draft_behind') return 'Update the draft from live first'
    if (error.detail === 'draft_moved')
      return 'The draft changed while you were looking. Reload and try again'
    if (error.detail === 'invalid_path') return 'That name is not a valid file path'
  }
  return fallback(error)
}
