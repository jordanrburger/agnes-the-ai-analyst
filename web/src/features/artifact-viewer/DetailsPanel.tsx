import { Button, FormGroup, Label, TextInput, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  FactList,
  ListRow,
  OverflowMenu,
  ResourcePicker,
  SHARING_FIELD,
  SHARING_LABEL,
  SidePanelSection,
  StateView,
  TagsEditor,
  Timestamp,
  type PickerItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { ArtifactView, ViewerContext } from './api'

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

export interface DetailsContext {
  api: ApiClient
  artifact: ArtifactView
  viewer: ViewerContext | null | undefined
  manage: boolean
  head: number | null
  publicLinks: boolean
}

export function DetailsBody({ ctx }: { ctx: DetailsContext }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <Summary ctx={ctx} />
      <Related ctx={ctx} />
      <About ctx={ctx} />
      <Tags ctx={ctx} />
    </div>
  )
}

function Summary({ ctx }: { ctx: DetailsContext }) {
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
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Could not generate a summary'),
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
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Could not save the summary'),
  })
  if (!a.head_summary && !(a.head_keywords?.length ?? 0) && !canEdit) return null
  return (
    <SidePanelSection
      title="Summary"
      description={ctx.head ? `v${ctx.head}` : undefined}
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
          <FormGroup>
            <Label htmlFor={summaryId}>Summary</Label>
            <Textarea
              id={summaryId}
              minRows={3}
              maxLength={2000}
              placeholder="One or two sentences: what this is and who it is for."
              value={text}
              onValueChange={setText}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor={keywordsId}>Keywords</Label>
            <TextInput
              id={keywordsId}
              placeholder="revenue, q3, board"
              value={keywords}
              onValueChange={setKeywords}
            />
            <FormGroup.Help>Comma-separated, at most 20.</FormGroup.Help>
          </FormGroup>
          <div className="tw:flex tw:flex-wrap tw:gap-2">
            <Button disabled={save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? 'Saving…' : 'Save summary'}
            </Button>
            <Button
              variant="secondary"
              disabled={!ctx.viewer?.ai_available || generate.isPending}
              onClick={() => generate.mutate()}
            >
              {generate.isPending ? 'Generating…' : 'Generate with AI'}
            </Button>
            <Button variant="invisible" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
          {!ctx.viewer?.ai_available && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              AI suggestions aren’t set up on this instance. Ask an admin to turn them on.
            </p>
          )}
        </div>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
          <p className="tw:m-0">
            {a.head_summary ||
              `No summary for v${ctx.head ?? '—'} yet.${canEdit ? ' Add one or two sentences so the list and search can describe it.' : ''}`}
          </p>
          {(a.head_keywords?.length ?? 0) > 0 && (
            <div className="tw:flex tw:flex-wrap tw:gap-2">
              {a.head_keywords!.map((k) => (
                <AppLink key={k} href={`/artifacts?topic=${encodeURIComponent(k.toLowerCase())}`}>
                  {k}
                </AppLink>
              ))}
            </div>
          )}
          {a.head_summary_source === 'llm' && (
            <span className="tw:text-muted-foreground">
              Generated by the assistant from the document.
            </span>
          )}
        </div>
      )}
    </SidePanelSection>
  )
}

function Related({ ctx }: { ctx: DetailsContext }) {
  const a = ctx.artifact
  const queryClient = useQueryClient()
  const [picking, setPicking] = useState(false)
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
        meta: r.status === 'final' ? 'Final' : 'Draft',
      }))
  }
  return (
    <SidePanelSection
      title="Related"
      description="Related artifacts, references and links to here."
      end={
        canChange ? (
          <Button variant="secondary" size="small" onClick={() => setPicking(true)}>
            Add related
          </Button>
        ) : undefined
      }
    >
      {links.isPending ? (
        <StateView state="loading" message="Loading links…" />
      ) : links.isError ? (
        <StateView state="failed" message="Could not load the links." />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {groups.map((g) => (
            <div key={g.label} className="tw:flex tw:flex-col tw:gap-1">
              <span className="tw:text-sm tw:font-medium">
                {g.label} · {g.rows.length}
              </span>
              {g.rows.length === 0 ? (
                <span className="tw:text-sm tw:text-muted-foreground">{g.empty}</span>
              ) : (
                g.rows.map((r) => (
                  <ListRow
                    key={`${g.label}-${r.id}`}
                    href={`/artifacts/${encodeURIComponent(r.id)}`}
                    title={r.title || 'Untitled artifact'}
                    sub={[
                      r.status === 'final' ? 'Final' : 'Draft',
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
                ))
              )}
            </div>
          ))}
        </div>
      )}
      <ResourcePicker
        open={picking}
        title="Add related artifacts"
        kinds={[{ key: 'artifact', label: 'Artifacts', glyph: 'page', search }]}
        noun={{ one: 'artifact', other: 'artifacts' }}
        submitLabel={(n) => (n === 1 ? 'Add 1 artifact' : `Add ${n} artifacts`)}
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

function reach(a: ArtifactView, publicLinks: boolean): string {
  if (a.visibility === 'public' && publicLinks) return SHARING_LABEL.public
  if (a.visibility !== 'public' && a.instance_audience === 'everyone') return SHARING_LABEL.everyone
  return SHARING_LABEL.groups
}

function About({ ctx }: { ctx: DetailsContext }) {
  const a = ctx.artifact
  return (
    <SidePanelSection title="About">
      <FactList
        layout="rows"
        facts={[
          {
            label: 'Status',
            value: a.status === 'trashed' ? 'In trash' : a.status === 'final' ? 'Final' : 'Draft',
          },
          { label: 'Owner', value: ctx.viewer?.owner_name ?? '—' },
          { label: SHARING_FIELD, value: reach(a, ctx.publicLinks) },
          {
            label: 'Password',
            value: a.has_password
              ? a.password_active
                ? 'Set'
                : 'Stored, inactive (not a public link)'
              : 'None',
          },
          { label: 'Current version', value: ctx.head ? `v${ctx.head}` : '—' },
          { label: 'Your role', value: ROLE[ctx.viewer?.level ?? ''] ?? '—' },
          {
            label: 'Comments',
            value: `${a.comments_open ? 'Anyone who can open it' : 'Commenters and Editors'} · ${a.comments_visible ? 'visible to everyone' : 'each sees their own'}`,
          },
          {
            label: 'Updated',
            value: <Timestamp value={a.updated_at ? String(a.updated_at) : null} />,
          },
        ]}
      />
    </SidePanelSection>
  )
}

function Tags({ ctx }: { ctx: DetailsContext }) {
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
      title="Your tags"
      description={
        mine == null
          ? a.status === 'trashed'
            ? 'Tags can’t be changed while it is in the trash.'
            : 'Tags aren’t available for this account.'
          : 'Only you see your tags.'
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
