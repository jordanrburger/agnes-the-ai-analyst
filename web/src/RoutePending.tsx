import { useMatch, useRouterState } from '@tanstack/react-router'
import { readBootstrap } from './bootstrap'
import routeKinds from 'virtual:route-skeleton-kinds'
import { PageSkeleton, type PageSkeletonProps } from './patterns/PageSkeleton'

type RouteKind = (typeof routeKinds)[string]

const SKELETON: Record<RouteKind, PageSkeletonProps> = {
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
}

const routePath = (fullPath: string) =>
  fullPath.length > 1 ? fullPath.replace(/\/$/, '') : fullPath

const skeletonFor = (fullPath: string, pathname: string, focus: boolean): PageSkeletonProps => {
  const kind = routeKinds[routePath(fullPath)] ?? routeKinds[routePath(pathname)]
  if (kind === 'home' && !focus) return SKELETON.page
  return kind ? SKELETON[kind] : SKELETON.page
}

const servedKind =
  typeof document === 'undefined'
    ? undefined
    : document.querySelector<HTMLElement>('[data-page-skeleton]')?.dataset.kind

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

export function RoutePending() {
  const match = useMatch({ strict: false })
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  return <PageSkeleton {...skeletonFor(match.fullPath, pathname, homeFocus())} />
}
