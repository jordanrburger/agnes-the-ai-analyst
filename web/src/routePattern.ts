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
