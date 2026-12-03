import { Badge, Button, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { AppLink, KnowledgeMap, Note, Segmented } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi } from './api'
import { LinkRows } from './LinkRows'
import { artifactStatusWord } from './settings'
import {
  MAP_HEIGHT,
  hasConnections,
  isKnowledgeView,
  mapView,
  nodeCaption,
  LINK_SEARCH,
  initialView,
  rememberView,
  type KnowledgeView,
} from './knowledge'
import { humanError } from '../../api/errorMessages'

export interface KnowledgeSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  canEdit: boolean
  onShowDecision: (id: string) => void
}

export function KnowledgeSection({
  client,
  artifactId,
  canEdit,
  onShowDecision,
}: KnowledgeSectionProps) {
  const queryClient = useQueryClient()
  const opening = useRouterState({ select: (state) => initialView(state.location.search) })
  const [view, setView] = useState<KnowledgeView>(opening)
  const [selected, setSelected] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const graph = useQuery({
    queryKey: KEYS.graph(artifactId),
    queryFn: () => client.graph(artifactId),
  })
  const links = useQuery({
    queryKey: KEYS.links(artifactId),
    queryFn: () => client.links(artifactId),
  })
  const map = useMemo(() => (graph.data ? mapView(graph.data) : null), [graph.data])
  const term = search.trim()
  const results = useQuery({
    queryKey: ['artifact-detail', artifactId, 'related-search', term],
    queryFn: () => client.searchArtifacts(term),
    enabled: canEdit && term.length >= 2,
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS.graph(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.links(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.nearby(artifactId) })
  }
  const add = useMutation({
    mutationFn: (target: string) => client.addRelated(artifactId, target),
    onSuccess: () => {
      toast.success('Related artifact added')
      setSearch('')
      refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (target: string) => client.removeRelated(artifactId, target),
    onSuccess: () => {
      toast.success('Link removed')
      refresh()
    },
  })
  const related = new Set((links.data?.related ?? []).map((r) => r.id))
  const candidates = (results.data ?? [])
    .filter((row) => row.id !== artifactId && !related.has(row.id))
    .slice(0, 8)
  const node = graph.data && selected ? graph.data.nodes.find((n) => n.id === selected) : undefined

  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <Segmented
        type="single"
        aria-label="Knowledge map view"
        value={view}
        onValueChange={(value: string) => {
          if (!isKnowledgeView(value)) return
          setView(value)
          rememberView(value)
        }}
      >
        <Segmented.Item value="map">Map</Segmented.Item>
        <Segmented.Item value="list">List</Segmented.Item>
      </Segmented>
      {view === 'map' ? (
        graph.isError ? (
          <Note tone="danger">Could not load the context map.</Note>
        ) : !graph.data ? (
          <StateView state="loading" message="Loading the context map" />
        ) : !hasConnections(graph.data) ? (
          <p className="tw:m-0 tw:text-muted-foreground">
            No connections yet — add a related artifact or link to one from the document.
          </p>
        ) : (
          <>
            <KnowledgeMap
              bare
              legend
              label="Knowledge map"
              nodes={map?.nodes ?? []}
              links={map?.links ?? []}
              groups={map?.groups ?? []}
              height={MAP_HEIGHT}
              rings={map?.rings}
              selectedId={selected}
              onSelect={setSelected}
            />
            {node && !node.is_center && (
              <div className="tw:flex tw:items-center tw:gap-2">
                <span className="tw:text-muted-foreground">{nodeCaption(graph.data, node.id)}</span>
                <span className="tw:font-semibold">{node.title}</span>
                {node.type === 'decision' ? (
                  <Button variant="invisible" size="small" onClick={() => onShowDecision(node.id)}>
                    Show in Decisions
                  </Button>
                ) : (
                  <AppLink href={`/artifacts/${encodeURIComponent(node.id)}`}>
                    Open artifact →
                  </AppLink>
                )}
              </div>
            )}
          </>
        )
      ) : links.isError ? (
        <Note tone="danger">Could not load the links: {humanError(links.error)}</Note>
      ) : !links.data ? (
        <StateView state="loading" message="Loading the links" />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <LinkRows
            param={LINK_SEARCH.related}
            title="Related"
            empty="Nothing linked yet."
            rows={links.data.related}
            onRemove={canEdit ? (row) => remove.mutate(row.id) : undefined}
          />
          <LinkRows
            param={LINK_SEARCH.references}
            title="References"
            empty="This document links to no other artifact."
            rows={links.data.references}
          />
          <LinkRows
            param={LINK_SEARCH.referencedBy}
            title="Referenced by"
            empty="No other artifact links here."
            rows={links.data.referenced_by}
          />
        </div>
      )}
      {canEdit && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <TextInput
            aria-label="Add a related artifact"
            value={search}
            placeholder="Add a related artifact…"
            onValueChange={setSearch}
          />
          {term.length >= 2 && results.data && candidates.length === 0 && (
            <p className="tw:m-0 tw:text-muted-foreground">No matching artifact</p>
          )}
          {candidates.map((row) => (
            <div key={row.id} className="tw:flex tw:items-center tw:gap-2">
              <span>{row.title}</span>
              {artifactStatusWord(row.status) && (
                <Badge variant="pill" color="gray-inverse">
                  {artifactStatusWord(row.status)}
                </Badge>
              )}
              <Button
                variant="secondary"
                size="small"
                disabled={add.isPending}
                onClick={() => add.mutate(row.id)}
              >
                Add
              </Button>
            </div>
          ))}
          {(add.error || remove.error) && (
            <Note tone="danger">{(add.error ?? remove.error)?.message}</Note>
          )}
        </div>
      )}
    </div>
  )
}
