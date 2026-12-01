import { useQuery } from '@tanstack/react-query'
import { useMemo, useRef, useState } from 'react'
import { unwrap } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { KnowledgeMap, type KnowledgeMapView, useNarrow } from '../../patterns'
import {
  KnowledgeExplorer,
  mapLabel,
  mapState,
  summary,
  useKnowledge,
} from '../library/KnowledgeMapCard'
import { brandNames } from '../../brand'

const VIEW_KEY = 'library-knowledge-map-view'

function readView(): KnowledgeMapView {
  try {
    return localStorage.getItem(VIEW_KEY) === '3d' ? '3d' : '2d'
  } catch {
    return '2d'
  }
}

function writeView(view: KnowledgeMapView) {
  try {
    localStorage.setItem(VIEW_KEY, view)
  } catch {
    return
  }
}

export interface MapPick {
  explore?: '1'
  pick?: string
  doc?: string
}

function historyIndex(): number | null {
  const index = (window.history.state as { __TSR_index?: unknown } | null)?.__TSR_index
  return typeof index === 'number' ? index : null
}

export function KnowledgeMapBody({
  api,
  bootstrap,
  explore,
  pick,
  doc,
  onPick,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user' | 'instance'>
  explore: boolean
  pick?: string
  doc?: string
  onPick: (next: MapPick, how: 'push' | 'replace') => void
}) {
  const brand = brandNames(bootstrap.instance).short
  const knowledge = useKnowledge(api, bootstrap.switches?.knowledge === true, pick)
  const overview = knowledge.overview.data
  const collections = useQuery({
    queryKey: ['knowledge', 'map', 'folders'],
    queryFn: async () =>
      (await unwrap(api.GET('/api/collections'))) as {
        items: { id: string; name: string; slug: string }[]
      },
    enabled: pick !== undefined,
    staleTime: 60_000,
  })
  const folders = useMemo(
    () =>
      new Map((collections.data?.items ?? []).map((c) => [c.id, { name: c.name, slug: c.slug }])),
    [collections.data],
  )
  const narrow = useNarrow()
  const [view, setView] = useState<KnowledgeMapView>(readView)
  const chooseView = (next: KnowledgeMapView) => {
    setView(next)
    writeView(next)
  }
  const openedAt = useRef<number | null>(null)
  const open = explore || pick !== undefined
  const openMap = (id: string | null) => {
    openedAt.current = historyIndex()
    onPick({ explore: '1', pick: id ?? undefined }, 'push')
  }
  const select = (id: string | null) => {
    if (!open) {
      openMap(id)
      return
    }
    if ((id ?? undefined) === pick) return
    onPick({ explore: '1', pick: id ?? undefined }, 'push')
  }
  const close = () => {
    const opened = openedAt.current
    const now = historyIndex()
    openedAt.current = null
    if (opened !== null && now !== null && now > opened) window.history.go(opened - now)
    else onPick({}, 'push')
  }
  return (
    <div className="kmap-page">
      <KnowledgeMap
        label={mapLabel(brand, overview)}
        meta={overview ? summary(overview) : undefined}
        loading={!overview && !knowledge.overview.error}
        {...mapState(overview, knowledge.overview.error)}
        nodes={overview?.nodes ?? []}
        links={overview?.links ?? []}
        groups={overview?.groups ?? []}
        onSelect={(id) => {
          if (id) select(id)
        }}
        onExplore={overview ? () => openMap(null) : undefined}
        view={view}
        onViewChange={chooseView}
        height={narrow ? 360 : Math.max(520, Math.round(window.innerHeight - 290))}
        legend
      />
      {open && (
        <KnowledgeExplorer
          brand={brand}
          knowledge={knowledge}
          entityId={pick}
          claimId={doc}
          folderOf={(corpusId) => folders.get(corpusId)}
          onSelect={select}
          onOpenClaim={(claim) =>
            onPick({ explore: '1', pick, doc: claim ?? undefined }, 'replace')
          }
          onShowInLibrary={() => undefined}
          canShowInLibrary={() => false}
          onBack={(steps) => window.history.go(-steps)}
          linkTo={(id) => `${window.location.origin}/knowledge/map?pick=${encodeURIComponent(id)}`}
          onClose={close}
          view={view}
          onViewChange={chooseView}
        />
      )}
    </div>
  )
}
