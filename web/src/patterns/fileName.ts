import { shortDate, toDate, type MomentInput } from './moment'

const STORED_NAME =
  /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{32})(?:-(\d{8})-\d{6}(?:-\d+)?)?(?:\.[a-z0-9]{1,8})?$/i

const STAMPED_NAME = /^(.+)-(\d{8})-\d{6}-\d+(\.[a-z0-9]{1,8})?$/i

const PASTED_STEM = 'pasted'

const stampDate = (stamp: string) =>
  new Date(Number(stamp.slice(0, 4)), Number(stamp.slice(4, 6)) - 1, Number(stamp.slice(6, 8)))

const KIND_BY_EXT: Record<string, string> = {
  png: 'Image',
  jpg: 'Image',
  jpeg: 'Image',
  gif: 'Image',
  webp: 'Image',
  svg: 'Image',
  heic: 'Image',
  pdf: 'PDF',
  csv: 'Spreadsheet',
  tsv: 'Spreadsheet',
  xls: 'Spreadsheet',
  xlsx: 'Spreadsheet',
  doc: 'Document',
  docx: 'Document',
  md: 'Document',
  txt: 'Document',
}

export const isStoredFileName = (name: string) => STORED_NAME.test(name.trim())

export function fileKindFromName(name: string): string {
  const dot = name.lastIndexOf('.')
  return (dot > 0 && KIND_BY_EXT[name.slice(dot + 1).toLowerCase()]) || 'File'
}

export function readableFileName(
  name: string,
  { kind, at, now }: { kind?: string; at?: MomentInput; now?: Date } = {},
): string {
  const label = kind?.trim() || fileKindFromName(name)
  const match = STORED_NAME.exec(name.trim())
  if (!match) {
    const stamped = STAMPED_NAME.exec(name.trim())
    if (!stamped) return name
    const [, stem = '', day = '', ext = ''] = stamped
    if (stem.toLowerCase() !== PASTED_STEM) return `${stem}${ext}`
    return `${label} pasted ${shortDate(toDate(at) ?? stampDate(day), now)}`
  }
  const stamp = match[1]
  const date = toDate(at) ?? (stamp ? stampDate(stamp) : null)
  return date ? `${label} uploaded ${shortDate(date, now)}` : `${label} upload`
}
