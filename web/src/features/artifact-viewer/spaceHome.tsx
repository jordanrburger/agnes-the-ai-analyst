import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { SpaceOverview, type SpaceOverviewGroup } from '../../patterns'
import { formatRelative } from '../../patterns/timeFormat'
import { SERVER_SEARCH_MAX } from '../../patterns/listState'
import { memberSpacePath, spaceManageHref } from '../artifact-detail/model'
import { GRID_CARD_WIDTH, SMALL_CARD_WIDTH, useThumbs } from '../artifacts-filters/thumbs'

type SpaceIndex = components['schemas']['SpaceIndex']

const PAGE = 50

async function fetchIndex(api: ApiClient, id: string, q: string, offset: number) {
  const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/space-index', {
    params: { path: { artifact_id: id }, query: { limit: PAGE, offset, q, include_locked: true } },
  } as never)
  if (error || !response.ok) throw new Error('The space couldn’t be loaded.')
  return data as unknown as SpaceIndex
}

export function useSpaceHome(api: ApiClient, id: string, enabled: boolean) {
  return useQuery({
    queryKey: ['artifact-detail', id, 'space-home'],
    queryFn: () => fetchIndex(api, id, '', 0),
    enabled,
    staleTime: 30_000,
  })
}

function useDebounced(value: string, ms: number) {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms)
    return () => window.clearTimeout(timer)
  }, [value, ms])
  return settled
}

export function mergeIndex(
  pages: SpaceIndex[],
  shareId: string | null | undefined,
  trail: string[] | null,
  thumbFor: (id: string) => string | null = () => null,
): SpaceOverviewGroup[] {
  const path = memberSpacePath(trail ?? [], shareId)
  const seen = new Set<string>()
  const merged = new Map<string, SpaceOverviewGroup>()
  for (const page of pages)
    for (const group of page.groups) {
      const key = group.label ?? ''
      const target = merged.get(key) ?? { key: key || 'other', label: group.label ?? '', items: [] }
      for (const item of group.items) {
        if (seen.has(item.id)) continue
        seen.add(item.id)
        if (item.locked) {
          target.items.push({
            id: item.id,
            title: item.title,
            locked: true,
            href: item.request_access_url ?? '',
            summary: item.request_access_url
              ? 'You don’t have access to this one yet.'
              : 'You don’t have access to this one.',
            meta: item.request_access_url ? 'Request access' : undefined,
          })
          continue
        }
        target.items.push({
          id: item.id,
          title: item.title,
          summary: item.summary,
          ...coverOf(item, thumbFor(item.id)),
          meta: item.updated_at ? `Updated ${formatRelative(item.updated_at)}` : undefined,
          href:
            trail === null
              ? `/artifacts/${encodeURIComponent(item.id)}`
              : spaceManageHref(item.id, path.at(-1), path),
        })
      }
      merged.set(key, target)
    }
  const groups = [...merged.values()].map((g) =>
    g.label || merged.size === 1 ? g : { ...g, label: 'Other documents' },
  )
  return groups
}

export function SpaceHome({
  api,
  id,
  shareId,
  trail,
  first,
  summary,
  q = '',
  onSettings,
  staticPreviews = false,
}: {
  api: ApiClient
  id: string
  shareId: string | null | undefined
  trail: string[] | null
  first: SpaceIndex
  summary?: string | null
  q?: string
  onSettings?: () => void
  staticPreviews?: boolean
}) {
  const router = useRouter()
  const changeQuery = (next: string) =>
    void router.navigate({
      to: '.',
      search: (prev: Record<string, unknown>) => ({
        ...prev,
        q: next.slice(0, SERVER_SEARCH_MAX) || undefined,
      }),
      replace: true,
    } as never)
  const settled = useDebounced(q.trim(), 250)
  const index = useInfiniteQuery({
    queryKey: ['artifact-detail', id, 'space-home', settled],
    queryFn: ({ pageParam }) => fetchIndex(api, id, settled, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
    ...(settled === '' ? { initialData: { pages: [first], pageParams: [0] } } : {}),
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  })
  const pages = index.data?.pages ?? []
  const queryClient = useQueryClient()
  const thumbFor = useThumbs(
    api,
    JSON.stringify(['artifact-detail', id, 'space-home', settled]),
    pages.map((page) => page.groups.flatMap((group) => group.items)),
    first.index_layout === 'cards' ? GRID_CARD_WIDTH : SMALL_CARD_WIDTH,
    staticPreviews,
    () => void queryClient.invalidateQueries({ queryKey: ['artifact-detail', id, 'space-home'] }),
  )
  const groups = mergeIndex(pages, shareId, trail, thumbFor)
  const latest = pages.at(-1) ?? first
  return (
    <SpaceOverview
      title={first.title}
      summary={summary}
      layout={first.index_layout}
      groups={groups}
      state={
        index.isError
          ? 'failed'
          : index.isPending
            ? 'loading'
            : groups.every((g) => g.items.length === 0)
              ? settled
                ? 'nothing_found'
                : 'empty'
              : 'ready'
      }
      search={{ value: q, onChange: changeQuery }}
      notice={
        pages.some((p) => p.partial) ? 'Some connected artifacts are unavailable.' : undefined
      }
      more={
        latest.next_offset != null
          ? { onClick: () => void index.fetchNextPage(), busy: index.isFetchingNextPage }
          : undefined
      }
      editorNote={
        onSettings
          ? {
              text: 'Readers see this automatic overview instead of the authored page. Change it in Space settings.',
              action: { label: 'Space settings', onClick: onSettings },
            }
          : undefined
      }
      onOpen={(item) => {
        if (item.locked) {
          if (item.href) window.location.assign(item.href)
          return
        }
        void router.navigate({ href: item.href })
      }}
    />
  )
}

function coverOf(item: SpaceIndex['groups'][number]['items'][number], thumb: string | null) {
  if (thumb) return { cover: thumb }
  return item.cover_url && item.cover_source && item.cover_source !== 'generated'
    ? coverUrls(item.id)
    : { cover: null }
}

function coverUrls(id: string) {
  const base = `/api/artifacts/${encodeURIComponent(id)}/cover`
  return { cover: `${base}?w=480`, coverSrcSet: `${base}?w=480 480w, ${base} 1200w` }
}
