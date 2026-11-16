import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createElement, type ComponentType } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer, type Plugin, type ViteDevServer } from 'vite'
import { rootAttributes, routeArchetype } from './route-archetype'

const PAGE_SKELETON_FILE = 'page-skeleton.json'
const ROUTE_KINDS_MODULE = 'virtual:route-skeleton-kinds'
const RESOLVED_ROUTE_KINDS_MODULE = `\0${ROUTE_KINDS_MODULE}`

type Kind =
  | 'page'
  | 'index'
  | 'detail'
  | 'form'
  | 'prose'
  | 'prose-nav'
  | 'builder'
  | 'settings'
  | 'inbox'

const KIND_SOURCES: Record<Kind, { module: string; component: string; props?: object }> = {
  page: { module: '/src/patterns/PageSkeleton.tsx', component: 'PageSkeleton' },
  index: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'index' },
  },
  detail: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'detail' },
  },
  form: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'form' },
  },
  prose: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'prose' },
  },
  'prose-nav': {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'prose', nav: true },
  },
  builder: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'builder' },
  },
  settings: { module: '/src/patterns/settingsParts.tsx', component: 'SettingsPending' },
  inbox: { module: '/src/features/notifications/skeletons.tsx', component: 'InboxSkeleton' },
}

const ARCHETYPE_KINDS: Record<string, Kind> = {
  IndexPage: 'index',
  ListPanePage: 'index',
  DetailPage: 'detail',
  FormPage: 'form',
  ProseView: 'prose',
  BuilderShell: 'builder',
  ViewerPage: 'detail',
  SettingsOverview: 'settings',
  SettingsArea: 'settings',
}

const BESPOKE_KINDS: Record<string, Kind> = { 'routes/inbox': 'inbox' }

function routeFiles(routeTree: string): Map<string, string> {
  const files = new Map<string, string>()
  for (const [, name, file] of routeTree.matchAll(
    /^import \{ Route as (\w+)RouteImport \} from '\.\/([^']+)'$/gm,
  ))
    if (name && file) files.set(`${name}Route`, file)
  const byPath = new Map<string, string>()
  const block = routeTree.match(/export interface FileRoutesByFullPath \{([^}]*)\}/)?.[1] ?? ''
  for (const [, path, route] of block.matchAll(/'([^']+)': typeof (\w+)/g)) {
    const file = route && files.get(route)
    if (path && file) byPath.set(path.length > 1 ? path.replace(/\/$/, '') : path, file)
  }
  return byPath
}

function kindOf(root: string, file: string): Kind {
  const bespoke = BESPOKE_KINDS[file]
  if (bespoke) return bespoke
  const source = readFileSync(routeSourcePath(root, file), 'utf8')
  const archetype = routeArchetype(source)
  const kind = (archetype && ARCHETYPE_KINDS[archetype]) || 'page'
  return kind === 'prose' && rootAttributes(source).has('nav') ? 'prose-nav' : kind
}

const routeTreePath = (root: string) => join(root, 'src', 'routeTree.gen.ts')

const routeSourcePath = (root: string, file: string) => join(root, 'src', `${file}.tsx`)

function routeKinds(root: string): Record<string, Kind> {
  const routes: Record<string, Kind> = {}
  for (const [path, file] of routeFiles(readFileSync(routeTreePath(root), 'utf8')))
    routes[path] = kindOf(root, file)
  return routes
}

function routeSources(root: string): string[] {
  return [...routeFiles(readFileSync(routeTreePath(root), 'utf8')).values()].map((file) =>
    routeSourcePath(root, file),
  )
}

async function render(server: ViteDevServer, kind: Kind): Promise<string> {
  const source = KIND_SOURCES[kind]
  const module = await server.ssrLoadModule(source.module)
  const component = module[source.component] as ComponentType
  return renderToStaticMarkup(createElement(component, source.props))
}

export function pageSkeletonHtml(): Plugin {
  let root = process.cwd()
  return {
    name: 'agnes-page-skeleton',
    apply: 'build',
    configResolved(config) {
      root = config.root
    },
    async generateBundle() {
      const routes = routeKinds(root)
      const server = await createServer({
        configFile: false,
        root,
        logLevel: 'error',
        appType: 'custom',
        server: { middlewareMode: true, hmr: false, ws: false },
      })
      try {
        const kinds: Partial<Record<Kind, string>> = {}
        for (const kind of new Set<Kind>(['page', ...Object.values(routes)]))
          kinds[kind] = await render(server, kind)
        this.emitFile({
          type: 'asset',
          fileName: PAGE_SKELETON_FILE,
          source: JSON.stringify({ kinds, routes }),
        })
      } finally {
        await server.close()
      }
    },
  }
}

export function routeSkeletonKinds(): Plugin {
  let root = process.cwd()
  return {
    name: 'agnes-route-skeleton-kinds',
    configResolved(config) {
      root = config.root
    },
    resolveId(id) {
      return id === ROUTE_KINDS_MODULE ? RESOLVED_ROUTE_KINDS_MODULE : undefined
    },
    load(id) {
      if (id !== RESOLVED_ROUTE_KINDS_MODULE) return undefined
      for (const file of [routeTreePath(root), ...routeSources(root)]) this.addWatchFile(file)
      return `export default ${JSON.stringify(routeKinds(root))}`
    },
  }
}
