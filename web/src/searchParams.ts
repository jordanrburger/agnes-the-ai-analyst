import { stringifySearchWith } from '@tanstack/react-router'

const STRUCTURED = /^\s*["[{]/

function parseStructured(value: string): unknown {
  if (!STRUCTURED.test(value)) throw new SyntaxError('kept as typed')
  return JSON.parse(value)
}

function parseValue(value: string): unknown {
  try {
    return parseStructured(value)
  } catch {
    return value
  }
}

export function parseSearch(searchStr: string): Record<string, unknown> {
  const search: Record<string, unknown> = Object.create(null)
  for (const [key, raw] of new URLSearchParams(searchStr)) {
    const value = parseValue(raw)
    const previous = search[key]
    if (previous === undefined) search[key] = value
    else if (Array.isArray(previous)) previous.push(value)
    else search[key] = [previous, value]
  }
  return search
}

export const stringifySearch = stringifySearchWith(JSON.stringify, parseStructured)
