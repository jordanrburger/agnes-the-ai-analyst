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

export function parseSearch(searchStr: string): Record<string, unknown> {
  const search: Record<string, unknown> = Object.create(null)
  for (const [key, raw] of new URLSearchParams(searchStr)) {
    const value = key === 'file' ? raw : parseValue(raw)
    const previous = search[key]
    if (previous === undefined) search[key] = value
    else if (Array.isArray(previous)) previous.push(value)
    else search[key] = [previous, value]
  }
  return search
}

const stringifyStructuredSearch = stringifySearchWith(JSON.stringify, parseStructured)

export function stringifySearch(search: object): string {
  const serialized = stringifyStructuredSearch(search)
  const file = 'file' in search ? search.file : undefined
  if (typeof file !== 'string' || !STRUCTURED.test(file)) return serialized
  const params = new URLSearchParams(serialized)
  params.set('file', file)
  return `?${params}`
}

export const searchFlag = (value: unknown): boolean =>
  value === true || value === 1 || value === '1' || value === 'true'
