import type { LANGUAGE_MODE } from '@keboola/design/editors'

const BY_EXTENSION: Record<string, LANGUAGE_MODE> = {
  js: 'text/javascript',
  mjs: 'text/javascript',
  cjs: 'text/javascript',
  jsx: 'text/javascript',
  ts: 'text/typescript',
  tsx: 'text/typescript',
  mts: 'text/typescript',
  cts: 'text/typescript',
  py: 'text/x-python',
  pyi: 'text/x-python',
  json: 'application/json',
  geojson: 'application/json',
  sql: 'text/x-sql',
  sh: 'text/x-sh',
  bash: 'text/x-sh',
  zsh: 'text/x-sh',
  toml: 'text/x-toml',
  conf: 'text/x-toml',
  cfg: 'text/x-toml',
  ini: 'text/x-toml',
  r: 'text/x-rsrc',
  jsonnet: 'text/jsonnet',
  libsonnet: 'text/jsonnet',
}

export function languageFor(path: string): LANGUAGE_MODE {
  const name = path.slice(path.lastIndexOf('/') + 1)
  const dot = name.lastIndexOf('.')
  if (dot < 0) return 'text/plain'
  return BY_EXTENSION[name.slice(dot + 1).toLowerCase()] ?? 'text/plain'
}
