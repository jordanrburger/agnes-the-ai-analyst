import type { JsonValue } from '../../api/chatFrames'

export const MASKED = '••••••••'

const HEADER_CONTAINER = /headers$/i
const SENSITIVE_HEADER =
  /(^|[-_])(authorization|cookie|set-cookie|token|secret|api[-_]?key|password|signature|payment)($|[-_])/i
const HEADER_LINE = /^([ \t]*(?:[<>*][ \t]*)?)([A-Za-z0-9][A-Za-z0-9_-]*)([ \t]*:[ \t]*)([^\n]+)$/
const CREDENTIAL_HEADER =
  /^(?:(proxy-)?authorization|(set-)?cookie|(x[-_])?api[-_]?key|x-payment(-response)?|payment-signature|token|secret|password|passwd)$/i
const CREDENTIAL_SUFFIX = /^.+[-_](token|secret|key|password|signature)$/i
const CLI_HEADER_START = /(?:^|[ \t])(?:-H|--header)[ \t]*(?:=[ \t]*)?/gm
const AUTH_SCHEME = /^(?:bearer|basic|token|digest|negotiate|bot)$/i
const HEADER_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]*$/
const QUOTE_MAX_LINES = 4
const QUOTE_MAX_CHARS = 4096

const isCredentialName = (name: string) =>
  CREDENTIAL_HEADER.test(name) || CREDENTIAL_SUFFIX.test(name)

const isBreak = (ch: string | undefined) => ch === '\n' || ch === '\r'

const continuationLength = (text: string, i: number) => {
  if (text[i + 1] === '\n') return 2
  return text[i + 1] === '\r' && text[i + 2] === '\n' ? 3 : 0
}

const quoteCloses = (text: string, from: number, quote: string, escapes: boolean) => {
  const limit = Math.min(text.length, from + QUOTE_MAX_CHARS)
  let lines = 0
  let j = from
  while (j < limit) {
    const ch = text[j]
    if (ch === '\n') {
      lines += 1
      if (lines > QUOTE_MAX_LINES) return false
    }
    if (ch === '\\' && escapes) j += 2
    else if (ch === quote) return true
    else j += 1
  }
  return false
}

interface ShellArg {
  end: number
  name: string
  value: string
  colonAt: number
  quoteAtColon: string
}

const scanShellArg = (text: string, from: number): ShellArg => {
  const n = text.length
  let i = from
  let quote = ''
  let ansi = false
  let name = ''
  let value = ''
  let colonAt = -1
  let quoteAtColon = ''
  const take = (ch: string, next: number) => {
    if (colonAt >= 0) value += ch
    else if (ch === ':') {
      colonAt = next
      quoteAtColon = quote
    } else name += ch
  }
  while (i < n) {
    const c = text[i] ?? ''
    if (quote) {
      if (c === quote) {
        quote = ''
        ansi = false
        i += 1
      } else if (c === '\\' && (quote === '"' || ansi) && i + 1 < n) {
        const skip = continuationLength(text, i)
        if (!skip) take(text[i + 1] ?? '', i + 2)
        i += skip || 2
      } else {
        if (c === '\n' && !quoteCloses(text, i, quote, quote === '"' || ansi)) break
        take(c, i + 1)
        i += 1
      }
    } else if (c === ' ' || c === '\t' || isBreak(c)) {
      break
    } else if (c === '\\' && i + 1 < n) {
      const skip = continuationLength(text, i)
      if (!skip) take(text[i + 1] ?? '', i + 2)
      i += skip || 2
    } else if (c === '$' && text[i + 1] === "'") {
      quote = "'"
      ansi = true
      i += 2
    } else if (c === '"' || c === "'") {
      quote = c
      i += 1
    } else {
      take(c, i + 1)
      i += 1
    }
  }
  return { end: i, name, value, colonAt, quoteAtColon }
}

const skipBlanks = (text: string, from: number) => {
  let i = from
  while (i < text.length && (text[i] === ' ' || text[i] === '\t')) i += 1
  return i
}

const maskCliHeaderArg = (line: string, start: number) => {
  const arg = scanShellArg(line, start)
  const raw = line.slice(start, arg.end)
  if (arg.colonAt < 0 || !HEADER_NAME.test(arg.name) || !isCredentialName(arg.name)) {
    return { end: arg.end, text: raw }
  }
  if (arg.value.trim()) {
    let valueStart = skipBlanks(line, arg.colonAt)
    if (valueStart > arg.end) valueStart = arg.end
    let closer = arg.quoteAtColon
    const opener = line[valueStart]
    if (!closer && valueStart < arg.end && (opener === '"' || opener === "'")) {
      closer = opener
      valueStart += 1
    }
    const breaks = line.slice(valueStart, arg.end).replace(/[^\r\n]/g, '')
    return { end: arg.end, text: line.slice(start, valueStart) + MASKED + breaks + closer }
  }
  if (arg.value !== '' || arg.quoteAtColon || arg.colonAt !== arg.end)
    return { end: arg.end, text: raw }
  const next = skipBlanks(line, arg.end)
  if (next >= line.length || isBreak(line[next])) return { end: arg.end, text: raw }
  const schemeEnd = scanShellArg(line, next).end
  if (!AUTH_SCHEME.test(line.slice(next, schemeEnd))) return { end: arg.end, text: raw }
  const credential = skipBlanks(line, schemeEnd)
  const hasCredential =
    credential < line.length && line[credential] !== '-' && !isBreak(line[credential])
  const end = hasCredential ? scanShellArg(line, credential).end : schemeEnd
  return { end, text: raw + line.slice(arg.end, next) + MASKED }
}

const maskCliHeaders = (line: string) => {
  if (!line.includes('-H') && !line.includes('--header')) return line
  let out = ''
  let pos = 0
  const starts = new RegExp(CLI_HEADER_START.source, CLI_HEADER_START.flags)
  let match = starts.exec(line)
  while (match) {
    const start = match.index + match[0].length
    const masked = maskCliHeaderArg(line, start)
    out += line.slice(pos, start) + masked.text
    pos = masked.end
    starts.lastIndex = masked.end
    match = starts.exec(line)
  }
  return out + line.slice(pos)
}

const maskHeaderLine = (line: string) => {
  const ending = line.endsWith('\r') ? '\r' : ''
  const body = ending ? line.slice(0, -1) : line
  const match = HEADER_LINE.exec(body)
  if (!match || !match[4]?.trim() || !isCredentialName(match[2] ?? '')) return line
  return `${match[1]}${match[2]}${match[3]}${MASKED}${ending}`
}

const maskHeaderLines = (text: string) =>
  maskCliHeaders(text).split('\n').map(maskHeaderLine).join('\n')

const isRecord = (value: JsonValue): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const maskHeaderMap = (headers: Record<string, JsonValue>): Record<string, JsonValue> =>
  Object.fromEntries(
    Object.entries(headers).map(([name, value]) =>
      SENSITIVE_HEADER.test(name) && value !== null && value !== ''
        ? [name, MASKED]
        : [name, value],
    ),
  )

const maskHeaderPairs = (list: JsonValue[]): JsonValue[] =>
  list.map((item) =>
    isRecord(item) &&
    typeof item.name === 'string' &&
    typeof item.value === 'string' &&
    item.value !== '' &&
    isCredentialName(item.name)
      ? { ...item, value: MASKED }
      : item,
  )

export const maskSecrets = (value: JsonValue): JsonValue => {
  if (typeof value === 'string') return maskSecretText(value)
  if (Array.isArray(value)) return value.map(maskSecrets)
  if (!isRecord(value)) return value
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => {
      const inHeaderKey = HEADER_CONTAINER.test(key)
      if (inHeaderKey && isRecord(item)) return [key, maskHeaderMap(item)]
      if (inHeaderKey && Array.isArray(item)) return [key, maskSecrets(maskHeaderPairs(item))]
      return [key, maskSecrets(item)]
    }),
  )
}

export const maskSecretText = (text: string): string => {
  const head = text.trimStart()[0]
  if (head !== '{' && head !== '[') return maskHeaderLines(text)
  try {
    const parsed: JsonValue = JSON.parse(text)
    return JSON.stringify(maskSecrets(parsed), null, 2)
  } catch {
    return maskHeaderLines(text)
  }
}
