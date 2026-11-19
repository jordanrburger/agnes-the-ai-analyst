export const ROOT_TAB = '_root'
export const RENEW_AFTER_MS = 20 * 60 * 1000
export const RENEW_RETRY_MS = 60 * 1000

export interface DeclaredTab {
  id: string
  label: string
  path: string
}

export function framePath(slug: string, path: string | null | undefined): string {
  const base = `/apps/${encodeURIComponent(slug)}/`
  const rel = (path ?? '').trim().replace(/^\/+/, '')
  if (!rel) return base
  if (/^[a-z][a-z0-9+.-]*:/i.test(rel) || rel.includes('\\')) return base
  const route = rel.split(/[?#]/, 1)[0] ?? ''
  if (route.split('/').some((part) => part === '..' || part === '.')) return base
  return `${base}${rel}`
}

export function tabsOf(declared: DeclaredTab[] | undefined, appLabel: string) {
  if (!declared || declared.length === 0) return []
  return [
    { id: ROOT_TAB, label: appLabel, path: '' },
    ...declared.filter((tab) => tab.id !== ROOT_TAB),
  ]
}
