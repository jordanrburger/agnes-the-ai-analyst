import { useMatch, useRouterState } from '@tanstack/react-router'
import { readBootstrap } from './bootstrap'
import { routeKeyFor } from './routePattern'
import routeKinds from 'virtual:route-skeleton-kinds'
import {
  AgentsPageSkeleton,
  compactFromLocation,
  displayFromLocation,
  headerMetaFor,
  openFromLocation,
  rememberedListRows,
  rememberedPanelClosed,
} from './features/agents-list/skeletons'
import { PageSkeleton, type PageSkeletonProps } from './patterns/PageSkeleton'

type RouteKind = (typeof routeKinds)[string]

const SKELETON: Record<
  Exclude<RouteKind, 'agents' | 'artifact'> | 'home-classic',
  PageSkeletonProps
> = {
  page: { kind: 'page' },
  index: { kind: 'index' },
  detail: { kind: 'detail' },
  'detail-wide': { kind: 'detail', single: true },
  form: { kind: 'form' },
  prose: { kind: 'prose' },
  'prose-nav': { kind: 'prose', nav: true },
  builder: { kind: 'builder' },
  settings: { kind: 'form' },
  inbox: { kind: 'page' },
  home: { kind: 'home' },
  'home-classic': { kind: 'home', classic: true },
  viewer: { kind: 'viewer' },
}

const routePath = (fullPath: string) =>
  fullPath.length > 1 ? fullPath.replace(/\/$/, '') : fullPath

const routeKeys = Object.keys(routeKinds)

const kindOf = (fullPath: string, pathname: string): RouteKind | undefined => {
  const key = routeKeyFor(routeKeys, routePath(pathname)) ?? routePath(fullPath)
  return routeKinds[key]
}

const skeletonFor = (kind: RouteKind | undefined, focus: boolean): PageSkeletonProps => {
  if (kind === 'home' && !focus) return SKELETON['home-classic']
  if (kind === 'artifact') return artifactViewer() ? SKELETON.viewer : SKELETON.detail
  return kind && kind !== 'agents' ? SKELETON[kind] : SKELETON.page
}

const served =
  typeof document === 'undefined'
    ? undefined
    : document.querySelector<HTMLElement>('[data-page-skeleton]')?.dataset

const servedKind = served && 'classic' in served ? 'home-classic' : served?.kind

let focus: boolean | undefined

function homeFocus(): boolean {
  if (focus === undefined) {
    try {
      focus = readBootstrap().home?.focus ?? servedKind === 'home'
    } catch {
      focus = servedKind === 'home'
    }
  }
  return focus
}

function artifactViewer(): boolean {
  try {
    return readBootstrap().switches?.artifact_viewer === true
  } catch {
    return servedKind === 'viewer'
  }
}

export function RoutePending() {
  const match = useMatch({ strict: false })
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  const kind = kindOf(match.fullPath, pathname)
  if (kind === 'agents')
    return (
      <AgentsPageSkeleton
        rows={rememberedListRows()}
        panelClosed={rememberedPanelClosed()}
        meta={headerMetaFor(openFromLocation())}
        open={openFromLocation() !== null}
        compact={compactFromLocation()}
        display={displayFromLocation()}
      />
    )
  return <PageSkeleton {...skeletonFor(kind, homeFocus())} />
}
