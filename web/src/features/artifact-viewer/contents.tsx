import { FileTextIcon, LayersIcon, StickyNoteIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ContentsTree, StateView, type ContentsItem } from '../../patterns'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { spaceManageHref, spacePath } from '../artifact-detail/model'

type MapNode = components['schemas']['SpaceMapNode']
type SpaceMap = components['schemas']['SpaceMapResponse']

export interface SpaceTrailStep {
  id: string
  shareId: string
  title: string
}

export interface SpaceSearch {
  space?: string
  space_path?: string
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
          steps.unshift({ id: parent.id, shareId: parent.share_id!, title: parent.title })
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
  return `${base}${joiner}page=${encodeURIComponent(node.page_id)}#pd-pages`
}

function iconFor(kind: MapNode['kind']) {
  if (kind === 'space') return <LayersIcon aria-hidden size={14} />
  if (kind === 'page') return <StickyNoteIcon aria-hidden size={14} />
  return <FileTextIcon aria-hidden size={14} />
}

function roleText(role: string | null | undefined): string | undefined {
  return role ? `You are ${/^[aeiou]/i.test(role) ? 'an' : 'a'} ${role}` : undefined
}

export function treeFromMap(map: SpaceMap): ContentsItem[] {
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
          (a.kind === 'page' ? -1 : 0) - (b.kind === 'page' ? -1 : 0) || a.position - b.position,
      )
      .map((node) => ({
        id: node.id,
        label: node.title,
        icon: iconFor(node.kind),
        href: node.locked ? undefined : hrefFor(node),
        meta: roleText(node.role),
        group: node.kind === 'page' ? undefined : (node.group_label ?? null),
        current: node.current,
        onPath: node.ancestor,
        locked: node.locked
          ? {
              action:
                node.access_reason === 'no_access'
                  ? {
                      label: 'Request access',
                      href:
                        node.request_access_url ??
                        `/artifacts-access?share=${encodeURIComponent(node.share_id)}`,
                    }
                  : undefined,
            }
          : undefined,
        children: node.cycle ? [] : build(node.id),
      }))
  return build(null)
}

export interface ContentsProps {
  api: ApiClient
  id: string
  title: string
  url: string | null | undefined
  shareId: string | null | undefined
  isSpace: boolean
  trail: SpaceTrailStep[]
}

function mapHref(url: string | null | undefined, path: string | null | undefined) {
  if (!url || !path) return null
  try {
    return new URL(path, url).toString()
  } catch {
    return null
  }
}

export function Contents({ api, id, title, url, shareId, isSpace, trail }: ContentsProps) {
  const client = artifactDetailApi(api)
  const root = trail[0]?.id ?? (isSpace ? id : null)
  const currentPath = [...trail.map((s) => s.shareId), ...(shareId ? [shareId] : [])]
  const map = useQuery({
    queryKey: ['artifact-viewer', id, 'contents-map', root, currentPath.join(',')],
    enabled: !!root,
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/space-map', {
        params: { path: { artifact_id: root! }, query: { current_path: currentPath.join(',') } },
      } as never)
      if (error || !response.ok) throw new Error('The space couldn’t be loaded.')
      return data as unknown as SpaceMap
    },
  })
  const parents = useQuery({
    queryKey: ['artifact-detail', id, 'spaces'],
    queryFn: () => client.spaces(id),
    enabled: !root,
  })
  const useMap = !!root && !map.isError
  const pages = useQuery({
    queryKey: [...DETAIL_KEYS.detail(id), 'contents-pages'],
    queryFn: () => client.pages(id),
    enabled: !useMap,
  })

  if (useMap) {
    if (map.isPending) return <StateView state="loading" message="Loading the space…" />
    const full = mapHref(url, map.data.map_url)
    return (
      <ContentsTree
        label="Contents"
        items={treeFromMap(map.data)}
        notice={map.data.partial ? 'Some items in this space aren’t available to you.' : undefined}
        link={full ? { label: 'Open full map', href: full, external: true } : undefined}
      />
    )
  }

  const pageRows = (pages.data ?? []).filter((p) => p.id !== 'home' && !p.trashed_at)
  const spaces = root ? [] : (parents.data?.data ?? [])
  if (pages.isPending || (!root && parents.isPending))
    return <StateView state="loading" message="Loading contents…" />
  return (
    <ContentsTree
      label="Contents"
      choices={
        spaces.length > 0
          ? {
              heading: 'Explore it in a space',
              items: spaces.map((space) => ({
                id: space.id,
                label: space.title,
                href: spaceManageHref(id, space.share_id, [space.share_id!]),
              })),
            }
          : undefined
      }
      items={
        pageRows.length > 0
          ? [
              {
                id: 'home',
                label: title,
                icon: iconFor('artifact'),
                current: true,
                onPath: true,
                children: pageRows.map((p) => ({
                  id: p.id,
                  label: p.title,
                  icon: iconFor('page'),
                  href: `/artifacts/${encodeURIComponent(id)}?page=${encodeURIComponent(p.id)}#pd-pages`,
                })),
              },
            ]
          : []
      }
    />
  )
}
