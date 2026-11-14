export interface ImportRow {
  email: string
  name?: string | null
  unit?: string | null
  unit_path?: string[] | null
  manager_email?: string | null
  title?: string | null
}

export interface ImportBody {
  generated_at: string
  rows: ImportRow[]
}

export class ImportFileError extends Error {}

const COLUMNS = ['email', 'name', 'unit', 'unit_path', 'manager_email', 'title'] as const

export function csvRecords(text: string): string[][] {
  const records: string[][] = []
  let field = ''
  let record: string[] = []
  let quoted = false
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        field += '"'
        i += 1
      } else if (ch === '"') quoted = false
      else field += ch
    } else if (ch === '"') quoted = true
    else if (ch === ',') {
      record.push(field)
      field = ''
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i += 1
      record.push(field)
      records.push(record)
      record = []
      field = ''
    } else field += ch
  }
  if (quoted)
    throw new ImportFileError('A quoted value is never closed. Fix the file and import it again.')
  if (field !== '' || record.length > 0) {
    record.push(field)
    records.push(record)
  }
  return records.filter((row) => row.some((cell) => cell.trim() !== ''))
}

function clean(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : null
}

function path(value: unknown): string[] | null {
  if (Array.isArray(value)) {
    const parts = value.map(clean).filter((part): part is string => part !== null)
    return parts.length > 0 ? parts : null
  }
  const text = clean(value)
  if (!text) return null
  const parts = text
    .split(/\s*[/>]\s*/)
    .map((part) => part.trim())
    .filter(Boolean)
  return parts.length > 0 ? parts : null
}

function row(raw: Record<string, unknown>): ImportRow | null {
  const email = clean(raw.email)
  if (!email) return null
  const found: ImportRow = { email }
  if ('name' in raw) found.name = clean(raw.name)
  if ('unit' in raw) found.unit = clean(raw.unit)
  if ('unit_path' in raw) found.unit_path = path(raw.unit_path)
  if ('manager_email' in raw) found.manager_email = clean(raw.manager_email)
  if ('title' in raw) found.title = clean(raw.title)
  return found
}

function fromCsv(text: string): ImportRow[] {
  const [head, ...body] = csvRecords(text)
  if (!head) return []
  const names = head.map((cell) =>
    cell
      .replace(/^\uFEFF/, '')
      .trim()
      .toLowerCase(),
  )
  if (!names.includes('email'))
    throw new ImportFileError('The first line must name the columns, with an email column.')
  const wide = body.findIndex((cells) => cells.length > head.length)
  if (wide >= 0)
    throw new ImportFileError(
      `Line ${wide + 2} has more values than the header names. Quote values that contain a comma.`,
    )
  return body
    .map((cells) =>
      row(
        Object.fromEntries(
          COLUMNS.filter((column) => names.includes(column)).map((column) => [
            column,
            cells[names.indexOf(column)] ?? undefined,
          ]),
        ),
      ),
    )
    .filter((item): item is ImportRow => item !== null)
}

function fromJson(text: string): { rows: ImportRow[]; generatedAt?: string } {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    throw new ImportFileError('The file is not valid JSON.')
  }
  const list = Array.isArray(parsed)
    ? parsed
    : parsed && typeof parsed === 'object' && Array.isArray((parsed as { rows?: unknown }).rows)
      ? (parsed as { rows: unknown[] }).rows
      : null
  if (!list) throw new ImportFileError('The JSON must be a list of people or an object with rows.')
  const generatedAt =
    parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (clean((parsed as { generated_at?: unknown }).generated_at) ?? undefined)
      : undefined
  const rows = list
    .filter((item): item is Record<string, unknown> => !!item && typeof item === 'object')
    .map(row)
    .filter((item): item is ImportRow => item !== null)
  return { rows, generatedAt }
}

export function importBody(name: string, text: string, now: Date): ImportBody {
  const json =
    name.toLowerCase().endsWith('.json') ||
    text.trimStart().startsWith('[') ||
    text.trimStart().startsWith('{')
  const { rows, generatedAt } = json
    ? fromJson(text)
    : { rows: fromCsv(text), generatedAt: undefined }
  return { generated_at: generatedAt ?? now.toISOString(), rows }
}
