import type { LANGUAGE_MODE } from '@keboola/design/editors'

const BY_EXTENSION: Record<string, LANGUAGE_MODE> = {
  js: 'text/javascript',
  mjs: 'text/javascript',
  cjs: 'text/javascript',
  jsx: 'text/javascript',
  ts: 'text/typescript',
  tsx: 'text/typescript',
  py: 'text/x-python',
  json: 'application/json',
  sql: 'text/x-sql',
  sh: 'text/x-sh',
  toml: 'text/x-toml',
}

export function languageFor(path: string): LANGUAGE_MODE {
  const name = path.slice(path.lastIndexOf('/') + 1)
  const dot = name.lastIndexOf('.')
  if (dot < 0) return 'text/plain'
  return BY_EXTENSION[name.slice(dot + 1).toLowerCase()] ?? 'text/plain'
}
