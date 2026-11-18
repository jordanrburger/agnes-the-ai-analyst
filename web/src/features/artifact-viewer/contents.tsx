import { Button } from '@keboola/design'
import { FileTextIcon, FolderIcon, StickyNoteIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { lazy, Suspense, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ContentsTree, DialogShell, Note, StateView, type ContentsItem } from '../../patterns'
import type { FlowEdgeSpec, FlowNodeSpec } from '../../patterns/flowLayout'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { spaceManageHref, spacePath } from '../artifact-detail/model'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

type MapNode = components['schemas']['SpaceMapNode']
type SpaceMap = components['schemas']['SpaceMapResponse']

export interface SpaceTrailStep {
  id: string
  shareId: string
  title: string
  navigation: boolean
}

export interface SpaceSearch {
  space?: string
  space_path?: string
  page?: string
  page_version?: number
}

export function useSpaceTrail(
  api: ApiClient,
  id: string,
  shareId: string | null | undefined,
  search: SpaceSearch,
  enabled: boolean,
) {
  const requested = spacePath(search.space, search.space_path, shareId)
  const trail = useQuery({
    queryKey: ['artifact-viewer', id, 'space-trail', requested.join(',')],
    enabled: enabled && requested.length > 0,
    staleTime: 60_000,
    queryFn: async () => {
      const client = artifactDetailApi(api)
      const steps: SpaceTrailStep[] = []
      let child = id
      for (const share of [...requested].reverse()) {
        try {
          const parents = await client.spaces(child)
          const parent = parents.data.find((p) => p.share_id === share)
          if (!parent) break
          steps.unshift({
            id: parent.id,
            shareId: parent.share_id!,
            title: parent.title,
            navigation: parent.navigation_enabled !== false,
          })
          child = parent.id
        } catch {
          break
        }
      }
      return steps
    },
  })
  const steps = enabled ? (trail.data ?? []) : []
  return {
    steps,
    pending: enabled && requested.length > 0 && trail.isPending,
    crumbs: steps.map((step, index) => ({
      label: step.title,
      href: spaceManageHref(
        step.id,
        steps[index - 1]?.shareId,
        steps.slice(0, index).map((s) => s.shareId),
      ),
    })),
  }
}

function hrefFor(node: MapNode): string {
  const ancestors = node.path.slice(0, -1)
  const base = spaceManageHref(node.artifact_id, ancestors.at(-1), ancestors)
  if (node.kind !== 'page' || !node.page_id) return base
  const joiner = base.includes('?') ? '&' : '?'
  return `${base}${joiner}page=${encodeURIComponent(node.page_id)}`
}

function iconFor(kind: MapNode['kind']) {
  if (kind === 'space') return <FolderIcon aria-hidden size={14} />
  if (kind === 'page') return <StickyNoteIcon aria-hidden size={14} />
  return <FileTextIcon aria-hidden size={14} />
}

function roleText(role: string | null | undefined): string | undefined {
  return role ? `You are ${/^[aeiou]/i.test(role) ? 'an' : 'a'} ${role}` : undefined
}

function absolute(path: string | null | undefined, base: string | null | undefined): string | null {
  if (!path) return null
  try {
    return new URL(path, base ?? window.location.origin).toString()
  } catch {
    return null
  }
}

function lockedAction(
  node: MapNode,
  readerUrl: string | null | undefined,
): { label: string; href: string; external?: boolean } | undefined {
  if (node.access_reason === 'no_access')
    return {
      label: 'Request access',
      href:
        node.request_access_url ?? `/artifacts-access?share=${encodeURIComponent(node.share_id)}`,
    }
  const href = absolute(node.access_url, readerUrl)
  return href && node.action_label ? { label: node.action_label, href, external: true } : undefined
}

function withMore(
  items: ContentsItem[],
  node: MapNode,
  readerUrl: string | null | undefined,
): ContentsItem[] {
  const href = node.has_more ? absolute(node.explore_url, readerUrl) : null
  return href
    ? [
        ...items,
        { id: `${node.id}#more`, label: 'More in the full map', href, external: true, group: null },
      ]
    : items
}

export function treeFromMap(
  map: SpaceMap,
  readerUrl?: string | null,
  decorate?: (node: MapNode, item: ContentsItem) => ContentsItem,
): ContentsItem[] {
  const here = map.nodes.find((n) => n.current && n.kind !== 'page')?.artifact_id
  const byParent = new Map<string | null, MapNode[]>()
  for (const node of map.nodes) {
    const key = node.parent_id ?? null
    byParent.set(key, [...(byParent.get(key) ?? []), node])
  }
  const build = (parent: string | null): ContentsItem[] =>
    (byParent.get(parent) ?? [])
      .slice()
      .sort(
        (a, b) =>
          (a.kind === 'page' ? -1 : 0) - (b.kind === 'page' ? -1 : 0) ||
          a.position - b.position ||
          a.title.localeCompare(b.title),
      )
      .map((node) => {
        const item: ContentsItem = {
          id: node.id,
          label: node.title,
          icon: iconFor(node.kind),
          href: node.locked ? undefined : hrefFor(node),
          meta: roleText(node.role),
          group: node.kind === 'page' ? undefined : (node.group_label ?? null),
          current: node.current,
          alias: !node.current && node.kind !== 'page' && node.artifact_id === here,
          onPath: node.ancestor,
          locked: node.locked ? { action: lockedAction(node, readerUrl) } : undefined,
          children: node.cycle ? [] : withMore(build(node.id), node, readerUrl),
        }
        return decorate ? decorate(node, item) : item
      })
  return build(null)
}

function kindLabel(kind: MapNode['kind']): string {
  return kind === 'page' ? 'Page' : kind === 'space' ? 'Space' : 'Artifact'
}

function SpaceMapDialog({
  map,
  readerUrl,
  onClose,
}: {
  map: SpaceMap
  readerUrl: string | null | undefined
  onClose: () => void
}) {
  const router = useRouter()
  const nodes: FlowNodeSpec[] = map.nodes.map((node) => ({
    id: node.id,
    shape: 'card',
    tone: 'flow',
    glyph: node.locked ? 'locked' : node.kind,
    title: node.title,
    kindLabel: kindLabel(node.kind),
    detail: node.locked
      ? (node.action_label ?? 'Access required')
      : [roleText(node.role), node.current ? 'You are here' : null].filter(Boolean).join(' · '),
    openable: !node.locked || !!lockedAction(node, readerUrl),
  }))
  const edges: FlowEdgeSpec[] = map.edges.map((edge) => ({
    from: edge.source,
    to: edge.target,
    ...(edge.kind === 'reference' || edge.kind === 'related'
      ? { label: 'Link', reference: true }
      : {}),
  }))
  const current = map.nodes.find((node) => node.current)?.id ?? null
  const open = (id: string) => {
    const node = map.nodes.find((n) => n.id === id)
    if (!node) return
    onClose()
    if (!node.locked) {
      router.history.push(hrefFor(node))
      return
    }
    const action = lockedAction(node, readerUrl)
    if (action) window.location.assign(action.href)
  }
  return (
    <DialogShell
      open
      size="wide"
      title={`Map of ${map.root.title}`}
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <>
        {map.partial ? (
          <Note tone="neutral">
            This space is too large to show in full. It shows the part around this document.
          </Note>
        ) : null}
        <Suspense fallback={<StateView state="loading" message="Drawing the map…" />}>
          <FlowDiagram
            label={`Map of ${map.root.title}`}
            nodes={nodes}
            edges={edges}
            selectedId={current}
            focusSelected="auto"
            panOnDrag
            onOpen={open}
          />
        </Suspense>
      </>
    </DialogShell>
  )
}

export interface ContentsProps {
  api: ApiClient
  id: string
  title: string
  url: string | null | undefined
  shareId: string | null | undefined
  isSpace: boolean
  trail: SpaceTrailStep[]
  pageId?: string
  edit?: ContentsEdit
  changed?: (pageId: string | null) => boolean
  spaces?: boolean
}

export interface ContentsEdit {
  openPage: (pageId: string | null) => void
  navigate: (href: string) => void
  changed: (pageId: string | null) => boolean
  hint?: (pageId: string | null) => string | undefined
  action?: (pageId: string) => ReactNode
  footer?: ReactNode
}

export function Contents({
  api,
  id,
  title,
  url,
  shareId,
  isSpace,
  trail,
  pageId,
  edit,
  changed,
  spaces: spacesOn = true,
}: ContentsProps) {
  const client = artifactDetailApi(api)
  const [mapOpen, setMapOpen] = useState(false)
  const pageHref = (target?: string) => {
    const params = new URLSearchParams(window.location.search)
    for (const key of ['page', 'page_version', 'version', 'q', 'edit']) params.delete(key)
    if (target) params.set('page', target)
    const rest = params.toString()
    return `/artifacts/${encodeURIComponent(id)}${rest ? `?${rest}` : ''}`
  }
  const root = trail[0]?.id ?? (isSpace ? id : null)
  const currentPath = [...trail.map((s) => s.shareId), ...(shareId ? [shareId] : [])]
  const map = useQuery({
    queryKey: ['artifact-detail', id, 'contents-map', root, currentPath.join(','), pageId],
    enabled: !!root,
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/space-map', {
        params: {
          path: { artifact_id: root! },
          query: {
            current_path: currentPath.join(','),
            ...(pageId ? { current_page_id: pageId } : {}),
          },
        },
      } as never)
      if (error || !response.ok) throw new Error('The space couldn’t be loaded.')
      return data as unknown as SpaceMap
    },
  })
  const parents = useQuery({
    queryKey: ['artifact-detail', id, 'spaces'],
    queryFn: () => client.spaces(id),
    enabled: !root && spacesOn,
    retry: false,
  })
  const useMap = !!root && !map.isError
  const pages = useQuery({
    queryKey: [...DETAIL_KEYS.detail(id), 'contents-pages'],
    queryFn: () => client.pages(id),
    enabled: !useMap,
  })

  const editable = (item: ContentsItem, page: string | null): ContentsItem =>
    edit
      ? {
          ...item,
          onSelect: () => edit.openPage(page),
          changed: edit.changed(page),
          meta: edit.hint?.(page) ?? item.meta,
          action: page ? edit.action?.(page) : undefined,
        }
      : changed
        ? { ...item, changed: changed(page) }
        : item
  const decorate =
    edit || changed
      ? (node: MapNode, item: ContentsItem) =>
          node.artifact_id !== id || item.alias
            ? item
            : node.kind === 'page'
              ? node.page_id
                ? editable(item, node.page_id)
                : item
              : editable(item, null)
      : undefined

  if (useMap) {
    if (map.isPending) return <StateView state="loading" message="Loading the space…" />
    return (
      <>
        <ContentsTree
          label="Space contents"
          items={treeFromMap(map.data, url, decorate)}
          notice={map.data.partial ? 'This space is too large to show in full here.' : undefined}
          link={{ label: 'Open map', onSelect: () => setMapOpen(true) }}
          onNavigate={edit?.navigate}
          footer={edit?.footer}
        />
        {mapOpen && (
          <SpaceMapDialog map={map.data} readerUrl={url} onClose={() => setMapOpen(false)} />
        )}
      </>
    )
  }

  const pageRows = (pages.data ?? [])
    .filter((p) => p.id !== 'home' && !p.trashed_at)
    .sort((a, b) => (a.position ?? 0) - (b.position ?? 0) || a.title.localeCompare(b.title))
  const spaces = root ? [] : (parents.data?.data ?? [])
  if (pages.isPending || (!root && spacesOn && parents.isPending))
    return <StateView state="loading" message="Loading contents…" />
  if (spaces.length === 0 && pageRows.length === 0 && !edit)
    return <StateView state="empty" message="Nothing else to show for this artifact." />
  return (
    <>
      <ContentsTree
        label="Contents"
        onNavigate={edit?.navigate}
        choices={
          spaces.length > 0
            ? {
                heading: 'In spaces',
                items: spaces.map((space) => ({
                  id: space.id,
                  label: space.title,
                  icon: iconFor('space'),
                  href: spaceManageHref(id, space.share_id, [space.share_id!]),
                })),
              }
            : undefined
        }
        items={
          pageRows.length > 0 || edit
            ? [
                editable(
                  {
                    id: 'home',
                    label: title,
                    icon: iconFor('artifact'),
                    current: !pageId,
                    href: !pageId ? undefined : pageHref(),
                    onPath: true,
                    children: pageRows.map((p) =>
                      editable(
                        {
                          current: p.id === pageId,
                          id: p.id,
                          label: p.title,
                          icon: iconFor('page'),
                          href: pageHref(p.id),
                        },
                        p.id,
                      ),
                    ),
                  },
                  null,
                ),
              ]
            : []
        }
        footer={edit?.footer}
      />
    </>
  )
}
