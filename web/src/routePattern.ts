// The server's route list speaks FastAPI (`{package_id}`); the file router speaks TanStack
// (`$package_id`). The parameter NAME is shared on purpose, so this is a spelling change only.
const PARAM = /\{([a-z_][a-z0-9_]*)\}/g

export function templateToRouterPath(template: string): string {
  return template.replace(PARAM, (_m, name: string) => `$${name}`)
}

const TRAILING_SPLAT = /\/\$$/
const TRAILING_PATH_PARAM = /\/\{[a-z_][a-z0-9_]*:path\}$/

export function matchesTemplate(serverOrRouterTemplate: string, pathname: string): boolean {
  const template = serverOrRouterTemplate.replace(TRAILING_PATH_PARAM, '/$')
  const hasSplat = TRAILING_SPLAT.test(template)
  const prefix = hasSplat ? template.slice(0, -2) : template
  const parts = prefix.split(PARAM)
  // split() with one capture group alternates literal, name, literal, …
  const source = parts
    .map((part, i) => (i % 2 === 1 ? '[^/]+' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    .join('')
  const pattern = hasSplat ? `^${source}/.+$` : `^${source}$`
  return new RegExp(pattern).test(pathname)
}

export function templateParams(
  serverTemplate: string,
  pathname: string,
): Record<string, string> | null {
  const template = serverTemplate.replace(TRAILING_PATH_PARAM, '/$')
  const hasSplat = TRAILING_SPLAT.test(template)
  const parts = (hasSplat ? template.slice(0, -2) : template).split(PARAM)
  const names = parts.filter((_part, i) => i % 2 === 1)
  const source = parts
    .map((part, i) => (i % 2 === 1 ? '([^/]+)' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    .join('')
  const match = new RegExp(hasSplat ? `^${source}/(.+)$` : `^${source}$`).exec(pathname)
  if (!match) return null
  const values = match.slice(1).map((value) => {
    try {
      return decodeURIComponent(value)
    } catch {
      return value
    }
  })
  const params: Record<string, string> = {}
  names.forEach((name, i) => {
    params[name] = values[i] ?? ''
  })
  if (hasSplat) params._splat = values[names.length] ?? ''
  return params
}

export type ServerRoute = { path: string; spa: boolean; literal_siblings?: string[] }

// Whether the server answers `pathname` with the SPA shell, with the server's own precedence: a
// literal sibling the template would also match (`/admin/data-packages/new` under
// `/admin/data-packages/{package_id}`) is a different page, and the server serves it first. A
// client-side transition never reaches the server's router, so the bootstrap names those siblings
// and this is the one place both the gate and the handoff ask.
export function servedAsSpa(routes: ServerRoute[], pathname: string): boolean {
  return routes.some(
    (r) =>
      r.spa &&
      (r.path === pathname ||
        (matchesTemplate(r.path, pathname) && !(r.literal_siblings ?? []).includes(pathname))),
  )
}

export function shellSection(path: string): string {
  const parts = (path.split('?')[0] ?? '').split('/').filter(Boolean)
  return (parts[0] === 'admin' ? parts.slice(0, 2) : parts.slice(0, 1)).join('/')
}

export function leavesShell(
  routes: ServerRoute[],
  currentRoute: string,
  href: string,
  embedded: boolean,
): boolean {
  if (!href.startsWith('/') || href.startsWith('//')) return true
  const pathname = href.split(/[?#]/)[0] ?? href
  if (!servedAsSpa(routes, pathname)) return true
  return !embedded && shellSection(pathname) !== shellSection(currentRoute)
}
