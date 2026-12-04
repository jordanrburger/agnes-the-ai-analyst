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
  | 'detail-wide'
  | 'form'
  | 'prose'
  | 'prose-nav'
  | 'builder'
  | 'settings'
  | 'inbox'
  | 'agents'
  | 'home'
  | 'home-classic'
  | 'viewer'
  | 'artifact'

type RenderedKind = Exclude<Kind, 'artifact'>

const KIND_SOURCES: Record<RenderedKind, { module: string; component: string; props?: object }> = {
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
  'detail-wide': {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'detail', single: true },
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
  agents: { module: '/src/features/agents-list/skeletons.tsx', component: 'AgentsPageSkeleton' },
  home: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'home' },
  },
  'home-classic': {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'home', classic: true },
  },
  viewer: {
    module: '/src/patterns/PageSkeleton.tsx',
    component: 'PageSkeleton',
    props: { kind: 'viewer' },
  },
}

const ARCHETYPE_KINDS: Record<string, Kind> = {
  IndexPage: 'index',
  ListPanePage: 'index',
  DetailPage: 'detail',
  FormPage: 'form',
  ProseView: 'prose',
  BuilderShell: 'builder',
  ViewerPage: 'viewer',
  SettingsOverview: 'settings',
  SettingsArea: 'settings',
}

const BESPOKE_KINDS: Record<string, Kind> = {
  'routes/inbox': 'inbox',
  'routes/dashboard': 'home',
  'routes/agents/index': 'agents',
}

const SWITCHED_KINDS: Record<string, Kind> = {
  'routes/artifacts/$artifact_id/index': 'artifact',
}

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

const VARIANTS: Partial<Record<Kind, { attribute: string; kind: Kind }>> = {
  detail: { attribute: 'wide', kind: 'detail-wide' },
  prose: { attribute: 'nav', kind: 'prose-nav' },
}

function variantOf(kind: Kind, attributes: Set<string>): Kind {
  const variant = VARIANTS[kind]
  return variant && attributes.has(variant.attribute) ? variant.kind : kind
}

function kindOf(root: string, file: string): Kind {
  const bespoke = BESPOKE_KINDS[file] ?? SWITCHED_KINDS[file]
  if (bespoke) return bespoke
  const source = readFileSync(routeSourcePath(root, file), 'utf8')
  const archetype = routeArchetype(source)
  return variantOf((archetype && ARCHETYPE_KINDS[archetype]) || 'page', rootAttributes(source))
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

const SHAPE_SCRIPTS: Partial<
  Record<Kind, { module: string; name: string; into: RegExp; at?: 'end' }>
> = {
  'home-classic': {
    module: '/src/patterns/homeShape.ts',
    name: 'HOME_SHAPE_SCRIPT',
    into: /<div class="[^"]*page-skeleton__home--classic[^"]*"[^>]*>/,
  },
  agents: {
    module: '/src/features/agents-list/skeletons.tsx',
    name: 'AGENTS_SHAPE_SCRIPT',
    into: /<\/div>$/,
    at: 'end',
  },
}

async function render(server: ViteDevServer, kind: RenderedKind): Promise<string> {
  const source = KIND_SOURCES[kind]
  const module = await server.ssrLoadModule(source.module)
  const component = module[source.component] as ComponentType
  const html = renderToStaticMarkup(createElement(component, source.props))
  const shape = SHAPE_SCRIPTS[kind]
  if (!shape) return html
  const script = (await server.ssrLoadModule(shape.module))[shape.name] as string
  return html.replace(shape.into, (tag) =>
    shape.at === 'end' ? `<script>${script}</script>${tag}` : `${tag}<script>${script}</script>`,
  )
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
        const kinds: Partial<Record<RenderedKind, string>> = {}
        const used = new Set<RenderedKind>(['page'])
        for (const kind of Object.values(routes))
          if (kind === 'artifact') used.add('viewer').add('detail')
          else used.add(kind)
        if (used.has('home')) used.add('home-classic')
        for (const kind of used) kinds[kind] = await render(server, kind)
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
