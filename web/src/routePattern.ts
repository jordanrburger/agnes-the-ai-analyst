// The server's route list speaks FastAPI (`{package_id}`); the file router speaks TanStack
// (`$package_id`). The parameter NAME is shared on purpose, so this is a spelling change only.
const PARAM = /\{([a-z_][a-z0-9_]*)\}/g

export function templateToRouterPath(template: string): string {
  return template.replace(PARAM, (_m, name: string) => `$${name}`)
}

export function matchesTemplate(template: string, pathname: string): boolean {
  const parts = template.split(PARAM)
  // split() with one capture group alternates literal, name, literal, …
  const source = parts
    .map((part, i) => (i % 2 === 1 ? '[^/]+' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    .join('')
  return new RegExp(`^${source}$`).test(pathname)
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
