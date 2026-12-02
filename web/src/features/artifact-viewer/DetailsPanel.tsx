import { Button, FormGroup, Label, TextInput, Textarea } from '@keboola/design'
import { SparklesIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  DialogShell,
  FactList,
  KnowledgeMap,
  ListRow,
  OverflowMenu,
  ResourcePicker,
  SettingGroup,
  SidePanelSection,
  StateView,
  TagsEditor,
  TagChip,
  Timestamp,
  type PickerItem,
} from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import {
  MAP_GROUPS,
  hasConnections,
  mapLinks,
  mapNodes,
  nodeCaption,
} from '../artifact-detail/knowledge'
import { artifactStatusWord, validUntilDate } from '../artifact-detail/settings'
import { joinValues } from '../artifacts-filters/state'
import type { ArtifactView, ViewerContext } from './api'
import { AiOff } from './DecisionsPanel'
import { humanError, placeErrors } from '../../api/errorMessages'
import { pluralize } from '../../patterns/pluralize'

interface LinkRow {
  id: string
  title?: string | null
  status?: string | null
  source_version?: number | null
}

interface Links {
  related: LinkRow[]
  references: LinkRow[]
  referenced_by: LinkRow[]
}

const ROLE: Record<string, string> = {
  read: 'Reader',
  contribute: 'Commenter',
  manage: 'Editor',
  owner: 'Owner',
  admin: 'Admin',
}

function problem(error: unknown, fallback: string): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail)
    return String((detail as { message: unknown }).message)
  return fallback
}

const SUMMARY_FIELDS = { summary: [], keywords: [] } as const

export interface DetailsContext {
  api: ApiClient
  artifact: ArtifactView
  viewer: ViewerContext | null | undefined
  manage: boolean
  head: number | null
  statusOn?: boolean
  onShowDecisions?: () => void
}

export function Summary({ ctx }: { ctx: DetailsContext }) {
  const a = ctx.artifact
  const summaryId = useId()
  const keywordsId = useId()
  const queryClient = useQueryClient()
  const canEdit = ctx.viewer?.can_edit_summary === true && a.status !== 'trashed'
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(a.head_summary ?? '')
  const [keywords, setKeywords] = useState((a.head_keywords ?? []).join(', '))
  const [token, setToken] = useState<string | null>(null)
  const [suggested, setSuggested] = useState<string | null>(null)
  const path = { artifact_id: a.id, number: ctx.head ?? 0 }
  const generate = useMutation({
    mutationFn: async () => {
      const { data, error, response } = await ctx.api.POST(
        '/api/artifacts/{artifact_id}/versions/{number}/summary/suggest',
        { params: { path }, body: {} } as never,
      )
      if (error || !response.ok) throw new Error(problem(error, 'Could not generate a summary'))
      return data as unknown as {
        summary?: string | null
        keywords: string[]
        suggestion_token: string
      }
    },
    meta: { errorShownInline: true },
    onSuccess: (r) => {
      setEditing(true)
      setText(r.summary ?? '')
      setKeywords(r.keywords.join(', '))
      setToken(r.suggestion_token)
      setSuggested(r.summary ?? '')
      toast.success('Suggestion ready — review it, then save')
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const save = useMutation({
    mutationFn: async () => {
      const words = keywords
        .split(',')
        .map((k) => k.trim())
        .filter(Boolean)
        .slice(0, 20)
      const { error, response } = await ctx.api.PATCH(
        '/api/artifacts/{artifact_id}/versions/{number}/summary',
        {
          params: { path },
          body: {
            summary: text.trim() || null,
            keywords: words,
            ...(token && text === suggested ? { suggestion_token: token } : {}),
          },
        } as never,
      )
      if (error || !response.ok) throw new Error(problem(error, 'Could not save the summary'))
    },
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Summary saved')
      setEditing(false)
      void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', a.id] })
      void queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(a.id) })
    },
    onError: (e) => {
      const rest = placeErrors(e, SUMMARY_FIELDS).rest
      if (rest) toast.error(rest)
    },
  })
  const server = placeErrors(save.error, SUMMARY_FIELDS)
  if (!a.head_summary && !(a.head_keywords?.length ?? 0) && !canEdit) return null
  return (
    <SidePanelSection
      title="Summary"
      description={
        !editing && !a.head_summary && !(a.head_keywords?.length ?? 0)
          ? 'No summary yet. One or two sentences help the list and search describe it.'
          : ctx.head
            ? `For version ${ctx.head}`
            : undefined
      }
      end={
        canEdit && !editing ? (
          <Button variant="secondary" size="small" onClick={() => setEditing(true)}>
            {a.head_summary ? 'Edit summary' : 'Add summary'}
          </Button>
        ) : undefined
      }
    >
      {editing ? (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <FormGroup state={server.at('summary') ? 'error' : 'default'}>
            <Label htmlFor={summaryId}>Summary</Label>
            <Textarea
              id={summaryId}
              minRows={3}
              maxLength={2000}
              placeholder="One or two sentences: what this is and who it is for."
              value={text}
              onValueChange={setText}
            />
            {server.at('summary') && (
              <FormGroup.Error role="alert">{server.at('summary')}</FormGroup.Error>
            )}
          </FormGroup>
          <FormGroup state={server.at('keywords') ? 'error' : 'default'}>
            <Label htmlFor={keywordsId}>Tags</Label>
            <TextInput
              id={keywordsId}
              placeholder="revenue, q3, board"
              value={keywords}
              onValueChange={setKeywords}
            />
            <FormGroup.Help>
              Comma-separated, at most 20. Tags are public: everyone who can open it sees them and
              can filter Artifacts by them.
            </FormGroup.Help>
            {server.at('keywords') && (
              <FormGroup.Error role="alert">{server.at('keywords')}</FormGroup.Error>
            )}
          </FormGroup>
          <div className="tw:flex tw:flex-wrap tw:gap-2">
            <Button size="small" disabled={save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? 'Saving…' : 'Save summary'}
            </Button>
            {ctx.viewer?.ai_available ? (
              <Button
                variant="invisible"
                size="small"
                disabled={generate.isPending}
                onClick={() => generate.mutate()}
              >
                <SparklesIcon aria-hidden size={14} />
                {generate.isPending ? 'Writing…' : 'Write it for me'}
              </Button>
            ) : (
              <AiOff label="Write it for me" />
            )}
            <Button variant="invisible" size="small" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : a.head_summary || (a.head_keywords?.length ?? 0) > 0 ? (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {a.head_summary && (
            <ProseInline
              source={`${a.head_summary}${a.head_summary_source === 'llm' ? ' *(written by the assistant)*' : ''}`}
            />
          )}
          {(a.head_keywords?.length ?? 0) > 0 && (
            <div className="tw:flex tw:flex-wrap tw:gap-2">
              {a.head_keywords!.map((k) => (
                <AppLink key={k} href={topicHref(k)}>
                  <TagChip>{k}</TagChip>
                </AppLink>
              ))}
            </div>
          )}
          {(a.head_keywords?.length ?? 0) > 0 && (
            <span className="tw:text-sm tw:text-muted-foreground">
              Tags are public: everyone who can open it sees them.
            </span>
          )}
        </div>
      ) : null}
    </SidePanelSection>
  )
}

export function topicHref(tag: string): string {
  return `/artifacts?topic=${encodeURIComponent(JSON.stringify(joinValues([tag])))}`
}

export function Related({ ctx }: { ctx: DetailsContext }) {
  const a = ctx.artifact
  const queryClient = useQueryClient()
  const [picking, setPicking] = useState(false)
  const [mapping, setMapping] = useState(false)
  const detailApi = artifactDetailApi(ctx.api)
  const graph = useQuery({
    queryKey: DETAIL_KEYS.graph(a.id),
    queryFn: () => detailApi.graph(a.id),
  })
  const key = ['artifact-viewer', a.id, 'links']
  const links = useQuery({
    queryKey: key,
    queryFn: async () => {
      const { data, error, response } = await ctx.api.GET('/api/artifacts/{artifact_id}/links', {
        params: { path: { artifact_id: a.id } },
      } as never)
      if (error || !response.ok) throw new Error('Could not load the links.')
      return data as unknown as Links
    },
  })
  const canChange = ctx.manage && a.status !== 'trashed'
  const remove = useMutation({
    mutationFn: async (target: LinkRow) => {
      const { error, response } = await ctx.api.DELETE(
        '/api/artifacts/{artifact_id}/related/{target_id}',
        { params: { path: { artifact_id: a.id, target_id: target.id } } } as never,
      )
      if (error || !response.ok) throw new Error(problem(error, 'Could not remove the link.'))
      return target
    },
    onSuccess: (t) => {
      toast.success(`Removed the link to ${t.title || 'that artifact'}`)
      void queryClient.invalidateQueries({ queryKey: key })
    },
  })
  const related = links.data?.related ?? []
  const groups: { label: string; rows: LinkRow[]; empty: string; removable: boolean }[] = [
    {
      label: 'Related',
      rows: related,
      empty: canChange ? 'Nothing linked yet. Add one with Add related.' : 'Nothing linked yet.',
      removable: canChange,
    },
    {
      label: 'References',
      rows: links.data?.references ?? [],
      empty: 'This document links to no other artifact.',
      removable: false,
    },
    {
      label: 'Referenced by',
      rows: links.data?.referenced_by ?? [],
      empty: 'No other artifact links here.',
      removable: false,
    },
  ]
  const search = async (term: string): Promise<PickerItem[]> => {
    const { data } = await ctx.api.GET('/api/artifacts', {
      params: { query: { limit: 25, q: term } },
    } as never)
    const rows = (
      data as unknown as { data?: { id: string; title?: string | null; status?: string | null }[] }
    )?.data
    const taken = new Set([a.id, ...related.map((r) => r.id)])
    return (rows ?? [])
      .filter((r) => !taken.has(r.id))
      .map((r) => ({
        id: r.id,
        kind: 'artifact',
        name: r.title || 'Untitled artifact',
        meta: artifactStatusWord(r.status) ?? undefined,
      }))
  }
  return (
    <SidePanelSection
      title="Related"
      description={
        links.isSuccess && groups.every((g) => g.rows.length === 0)
          ? 'Nothing linked to or from it yet.'
          : undefined
      }
      end={
        canChange || (graph.data && hasConnections(graph.data)) ? (
          <div className="tw:flex tw:gap-2">
            {graph.data && hasConnections(graph.data) && (
              <Button variant="invisible" size="small" onClick={() => setMapping(true)}>
                Show map
              </Button>
            )}
            {canChange && (
              <Button variant="secondary" size="small" onClick={() => setPicking(true)}>
                Add related
              </Button>
            )}
          </div>
        ) : undefined
      }
    >
      {mapping && graph.data && (
        <MapDialog
          graph={graph.data}
          onClose={() => setMapping(false)}
          onShowDecisions={ctx.onShowDecisions}
        />
      )}
      {links.isPending ? (
        <StateView state="loading" message="Loading links…" />
      ) : links.isError ? (
        <StateView
          state="failed"
          message="Could not load the links."
          action={
            <Button variant="secondary" size="small" onClick={() => void links.refetch()}>
              Try again
            </Button>
          }
        />
      ) : groups.every((g) => g.rows.length === 0) ? null : (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {groups
            .filter((g) => g.rows.length > 0)
            .map((g) => (
              <SettingGroup key={g.label} title={`${g.label} · ${g.rows.length}`}>
                {g.rows.map((r) => (
                  <ListRow
                    key={`${g.label}-${r.id}`}
                    href={`/artifacts/${encodeURIComponent(r.id)}`}
                    title={r.title || 'Untitled artifact'}
                    sub={[
                      artifactStatusWord(r.status),
                      g.label !== 'Related' && r.source_version ? `v${r.source_version}` : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                    action={
                      g.removable ? (
                        <OverflowMenu
                          label={`Actions for ${r.title || 'this link'}`}
                          variant="invisible"
                          items={[
                            {
                              label: 'Remove link',
                              danger: true,
                              onSelect: () => remove.mutate(r),
                            },
                          ]}
                        />
                      ) : undefined
                    }
                  />
                ))}
              </SettingGroup>
            ))}
        </div>
      )}
      <ResourcePicker
        open={picking}
        title="Add related artifacts"
        kinds={[{ key: 'artifact', label: 'Artifacts', glyph: 'page', search }]}
        noun={{ one: 'artifact', other: 'artifacts' }}
        submitLabel={(n) => `Add ${pluralize(n, 'artifact')}`}
        busyLabel="Adding…"
        source="artifact-related"
        onDismiss={() => setPicking(false)}
        onSubmit={async (chosen) => {
          for (const item of chosen) {
            const { error, response } = await ctx.api.POST('/api/artifacts/{artifact_id}/related', {
              params: { path: { artifact_id: a.id } },
              body: { target: item.id },
            } as never)
            if (error || !response.ok) throw new Error(problem(error, 'Could not add the link.'))
          }
          toast.success(chosen.length === 1 ? 'Link added' : `${chosen.length} links added`)
          setPicking(false)
          void queryClient.invalidateQueries({ queryKey: key })
        }}
      />
    </SidePanelSection>
  )
}

type Graph = Awaited<ReturnType<ReturnType<typeof artifactDetailApi>['graph']>>

function MapDialog({
  graph,
  onClose,
  onShowDecisions,
}: {
  graph: Graph
  onClose: () => void
  onShowDecisions?: () => void
}) {
  const [selected, setSelected] = useState<string | null>(null)
  const node = graph.nodes.find((n) => n.id === selected)
  return (
    <DialogShell
      open
      size="wide"
      title="Knowledge map"
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <KnowledgeMap
          bare
          label="Knowledge map"
          nodes={mapNodes(graph)}
          links={mapLinks(graph)}
          groups={MAP_GROUPS}
          selectedId={selected}
          onSelect={setSelected}
        />
        {node && !node.is_center && (
          <div className="tw:flex tw:items-center tw:gap-2">
            <span className="tw:text-muted-foreground">{nodeCaption(graph, node.id)}</span>
            <span className="tw:font-semibold">{node.title}</span>
            {node.type !== 'decision' ? (
              <AppLink href={`/artifacts/${encodeURIComponent(node.id)}`}>Open artifact →</AppLink>
            ) : (
              onShowDecisions && (
                <Button
                  variant="invisible"
                  size="small"
                  onClick={() => {
                    onClose()
                    onShowDecisions()
                  }}
                >
                  Show in Decisions
                </Button>
              )
            )}
          </div>
        )}
      </div>
    </DialogShell>
  )
}

function systemFact(
  label: string,
  link: { label: string; href?: string | null } | null | undefined,
) {
  if (!link) return []
  return [
    {
      label,
      value: link.href ? <AppLink href={link.href}>{link.label}</AppLink> : link.label,
    },
  ]
}

export function About({ ctx }: { ctx: DetailsContext }) {
  const a = ctx.artifact
  return (
    <SidePanelSection title="About">
      <FactList
        layout="rows"
        facts={[
          { label: 'Owner', value: ctx.viewer?.owner_name ?? '—' },
          { label: 'Current version', value: ctx.head ? `v${ctx.head}` : '—' },
          { label: 'Your role', value: ROLE[ctx.viewer?.level ?? ''] ?? '—' },
          {
            label: 'Created',
            value: <Timestamp value={a.created_at ? String(a.created_at) : null} />,
          },
          ...(ctx.statusOn !== false && a.expires_at
            ? [{ label: 'Valid until', value: validUntilDate(a.expires_at) }]
            : []),
          ...systemFact('Content system', ctx.viewer?.content_system),
          ...systemFact('Design system', ctx.viewer?.design_system),
          {
            label: 'Updated',
            value: <Timestamp value={a.updated_at ? String(a.updated_at) : null} />,
          },
        ]}
      />
    </SidePanelSection>
  )
}

export function Tags({ ctx }: { ctx: DetailsContext }) {
  const a = ctx.artifact
  const queryClient = useQueryClient()
  const mine = ctx.viewer?.my_tags
  const counts = useQuery({
    queryKey: ['artifact-viewer', 'tag-counts'],
    queryFn: async () => {
      const { data } = await ctx.api.GET('/api/artifacts/tags', {} as never)
      return ((data as unknown as { data?: { tag: string; count: number }[] })?.data ?? []) as {
        tag: string
        count: number
      }[]
    },
    enabled: mine != null,
  })
  return (
    <SidePanelSection
      title="My labels"
      description={
        mine == null
          ? a.status === 'trashed'
            ? 'Labels can’t be changed while it is in the trash.'
            : 'Labels aren’t available for this account.'
          : 'Only you see your labels.'
      }
    >
      {mine != null && (
        <TagsEditor
          value={mine}
          tagCounts={counts.data ?? []}
          onChange={async (change) => {
            const { error, response } = await ctx.api.PUT('/api/artifacts/{artifact_id}/tags', {
              params: { path: { artifact_id: a.id } },
              body: change,
            } as never)
            if (error || !response.ok) throw new Error(problem(error, 'Could not save your tags'))
            void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', a.id, 'artifact'] })
          }}
        />
      )}
    </SidePanelSection>
  )
}
