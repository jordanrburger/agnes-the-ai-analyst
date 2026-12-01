import { stringifySearchWith } from '@tanstack/react-router'

const STRUCTURED = /^\s*["[{]/

function parseStructured(value: string): unknown {
  if (!STRUCTURED.test(value)) throw new SyntaxError('kept as typed')
  return JSON.parse(value)
}

function parseValue(value: string): unknown {
  if (!STRUCTURED.test(value)) return value
  try {
    return JSON.parse(value)
  } catch {
    return value
  }
}

function parseFilePath(raw: string): string {
  const decoded = parseValue(raw)
  if (
    typeof decoded === 'string' &&
    JSON.stringify(decoded) === raw &&
    parseValue(decoded) !== decoded
  )
    return decoded
  return raw
}

export function parseSearch(searchStr: string): Record<string, unknown> {
  const search: Record<string, unknown> = Object.create(null)
  for (const [key, raw] of new URLSearchParams(searchStr)) {
    const value = key === 'file' ? parseFilePath(raw) : parseValue(raw)
    const previous = search[key]
    if (previous === undefined) search[key] = value
    else if (Array.isArray(previous)) previous.push(value)
    else search[key] = [previous, value]
  }
  return search
}

export const stringifySearch = stringifySearchWith(JSON.stringify, parseStructured)

export const searchFlag = (value: unknown): boolean =>
  value === true || value === 1 || value === '1' || value === 'true'
