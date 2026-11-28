import type { Nav } from '../bootstrap'

type AdminNav = NonNullable<Nav['admin']>
type AdminSection = AdminNav['sections'][number]

export interface RailPlace {
  path: string
  query: URLSearchParams
}

export function railPlace(pathname: string, search: string): RailPlace {
  return { path: pathname, query: new URLSearchParams(search) }
}

const under = (path: string, prefix: string) => path === prefix || path.startsWith(prefix + '/')

export function isAdminPage(nav: Nav, { path, query }: RailPlace): boolean {
  const builder =
    (path.endsWith('/new') &&
      (path.startsWith('/admin/mcp-sources') || path.startsWith('/admin/data-packages'))) ||
    path.startsWith('/admin/linked-apps')
  const fromAdmin = query.get('from') === 'admin'
  return (
    (under(path, '/admin') && (fromAdmin || !builder)) ||
    (path === '/inbox' && fromAdmin && nav.user.admin)
  )
}

export function isAdminMode(nav: Nav, place: RailPlace): boolean {
  return isAdminPage(nav, place) && nav.style !== 'topbar' && nav.user.admin
}

export type RailRow =
  | 'new-chat'
  | 'home'
  | 'inbox'
  | 'chats'
  | 'agents'
  | 'people'
  | 'artifacts'
  | 'apps'
  | 'decisions'
  | 'knowledge'
  | 'workflows'
  | 'plugins'
  | 'marketplace'
  | 'data-packages'
  | 'memory'
  | 'library'
  | 'wallet'
  | 'activity'
  | 'admin'
  | 'improvement'

export function activeRows(nav: Nav, place: RailPlace): Set<RailRow> {
  const { path, query } = place
  const named = nav.can.named_browse_destinations === true
  const bands = nav.can.rail_library_bands === true
  const knowledge = nav.can.knowledge_enabled === true
  const onLibraryPath = path === '/library'
  const bandPackages =
    onLibraryPath &&
    (query.get('section') === 'data_package' || (knowledge && query.get('view') === 'data'))
  const bandMemory = onLibraryPath && query.get('section') === 'memory_domain' && !bandPackages
  const bandMarketplace =
    onLibraryPath && query.get('scope') === 'available' && !(bandPackages || bandMemory)
  const definitionPaths =
    path.startsWith('/semantic-layer') ||
    under(path, '/metric-catalog') ||
    under(path, '/certified-queries')
  const definitions = !knowledge && definitionPaths
  const knowledgePaths =
    path.startsWith('/knowledge') ||
    path.startsWith('/decisions') ||
    path.startsWith('/memory') ||
    definitionPaths
  const marketplace = named
    ? path.startsWith('/marketplace') || path === '/skills'
    : bands && bandMarketplace
  const dataPackages = named
    ? path.startsWith('/data-packages') || path.startsWith('/catalog') || definitions
    : bands && bandPackages
  const memory = (named ? path.startsWith('/memory') : bands && bandMemory) && !knowledge
  const showPlugins = nav.can.plugins_destination === true && !named
  const plugins =
    showPlugins &&
    (path.startsWith('/plugins') ||
      path.startsWith('/marketplace') ||
      path === '/skills' ||
      path.startsWith('/store/') ||
      path.startsWith('/connections/'))
  const apps = under(path, '/apps')
  const appsInArtifacts =
    nav.can.can_artifacts === true &&
    nav.can.data_apps === true &&
    nav.can.apps_in_artifacts === true
  const libraryPaths =
    path.startsWith('/library') ||
    path === '/artefacts' ||
    (!named && (path.startsWith('/catalog') || (!showPlugins && path.startsWith('/marketplace'))))
  const onBrainList =
    knowledge &&
    nav.can.brain_pages === true &&
    path === '/artifacts' &&
    query.get('origin') === 'brain'
  const knowledgeOn =
    knowledge &&
    (knowledgePaths || libraryPaths || onBrainList) &&
    !(marketplace || dataPackages || plugins)
  const library =
    !knowledge &&
    (path.startsWith('/library') ||
      path === '/artefacts' ||
      (!named && definitions) ||
      (!named &&
        (path.startsWith('/catalog') ||
          path.startsWith('/memory/d') ||
          (!showPlugins && path.startsWith('/marketplace'))))) &&
    !(marketplace || dataPackages || memory || plugins || knowledgeOn)
  const on: Array<[RailRow, boolean]> = [
    ['new-chat', path === '/chat' && !query.get('session')],
    ['home', path === '/dashboard'],
    ['inbox', path === '/inbox'],
    ['chats', path.startsWith('/chats')],
    ['agents', under(path, '/agents')],
    ['people', under(path, '/people')],
    ['artifacts', (path.startsWith('/artifacts') && !onBrainList) || (apps && appsInArtifacts)],
    ['apps', apps],
    ['decisions', under(path, '/decisions') && !knowledge],
    ['knowledge', knowledgeOn],
    ['workflows', under(path, '/workflows')],
    ['plugins', plugins],
    ['marketplace', marketplace],
    ['data-packages', dataPackages],
    ['memory', memory],
    ['library', library],
    ['wallet', under(path, '/wallet')],
    ['activity', path.startsWith('/me/activity') || path === '/activity'],
    ['admin', isAdminPage(nav, place)],
    ['improvement', path.startsWith('/admin/improvement')],
  ]
  return new Set(on.filter(([, active]) => active).map(([row]) => row))
}

function sectionEntries(section: AdminSection) {
  return section.tabs.length ? section.tabs : section.items
}

function longest<T>(candidates: Array<[string, T]>, path: string): T | null {
  let best: T | null = null
  let bestLength = -1
  for (const [prefix, value] of candidates) {
    if (under(path, prefix) && prefix.length > bestLength) {
      bestLength = prefix.length
      best = value
    }
  }
  return best
}

export function adminActiveHref(admin: AdminNav, path: string): string | null {
  return longest(
    admin.sections.flatMap((s) =>
      sectionEntries(s).flatMap((e) => e.match.map((m): [string, string] => [m, e.href])),
    ),
    path,
  )
}

export function adminActiveSection(admin: AdminNav, path: string): string | null {
  return longest(
    admin.sections.flatMap((s) =>
      [...s.match, ...sectionEntries(s).flatMap((e) => e.match)].map((m): [string, string] => [
        m,
        s.key,
      ]),
    ),
    path,
  )
}

export function holderActiveHref(holders: Nav['holders'], path: string): string | null {
  return longest(
    (holders ?? []).flatMap((h) => h.match.map((m): [string, string] => [m, h.href])),
    path,
  )
}

export function adminHomeActive(path: string): boolean {
  return path.replace(/\/+$/, '') === '/admin'
}
