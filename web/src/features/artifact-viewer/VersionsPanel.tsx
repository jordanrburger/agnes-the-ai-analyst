import { Badge, Button, Checkbox, FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import {
  ArtifactFrame,
  CodeBlock,
  ConfirmAction,
  DialogShell,
  OverflowMenu,
  Segmented,
  StateView,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { embedSrc } from '../artifact-reading/ArtifactReading'
import { VIEWER_KEYS, type VersionRow } from './api'
import { versionWhen } from './bar'

type Diff = components['schemas']['ArtifactDiffJson']

export interface VersionsContext {
  api: ApiClient
  id: string
  url: string | null
  manage: boolean
  trashed: boolean
  head: number | null
  showing: number | null
  versions: VersionRow[]
  onView: (n: number) => void
  onCompare: (from: number, to: number) => void
}

type Pending = { kind: 'pin' | 'delete'; number: number } | null

export function VersionsBody({ ctx }: { ctx: VersionsContext }) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<Pending>(null)
  const path = { artifact_id: ctx.id }
  const act = useMutation({
    mutationFn: async (p: NonNullable<Pending>) => {
      const res =
        p.kind === 'pin'
          ? await ctx.api.PUT('/api/artifacts/{artifact_id}/head', {
              params: { path },
              body: { mode: 'pinned', number: p.number },
            } as never)
          : await ctx.api.DELETE('/api/artifacts/{artifact_id}/versions/{number}', {
              params: { path: { ...path, number: p.number } },
            } as never)
      if (res.error || !res.response.ok) {
        const detail = (res.error as { detail?: { message?: string } | string } | undefined)?.detail
        throw new Error(
          typeof detail === 'string' ? detail : (detail?.message ?? 'That didn’t work. Try again.'),
        )
      }
      return p
    },
    meta: { errorShownInline: true },
    onSuccess: (p) => {
      toast.success(
        p.kind === 'pin' ? `v${p.number} is now the current version` : `Deleted v${p.number}`,
      )
      setPending(null)
      void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', ctx.id] })
    },
  })
  const sorted = [...ctx.versions].sort((a, b) => b.number - a.number)
  if (sorted.length === 0) return <StateView state="empty" message="No versions yet." />
  const latest = sorted[0]?.number ?? null
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {sorted.length > 1 && latest !== null && (
        <div>
          <Button
            variant="secondary"
            size="small"
            onClick={() => ctx.onCompare(sorted[1]!.number, latest)}
          >
            Compare versions
          </Button>
        </div>
      )}
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
        {sorted.map((v) => {
          const isHead = v.number === ctx.head
          const menu =
            ctx.manage && !ctx.trashed
              ? [
                  ...(isHead
                    ? []
                    : [
                        {
                          label: 'Make current version',
                          onSelect: () => setPending({ kind: 'pin', number: v.number }),
                        },
                      ]),
                  {
                    label: 'Delete',
                    danger: true,
                    onSelect: () => setPending({ kind: 'delete', number: v.number }),
                  },
                ]
              : []
          return (
            <li
              key={v.number}
              className="tw:flex tw:flex-col tw:gap-1 tw:rounded-lg tw:border tw:border-border tw:p-3"
              aria-current={v.number === ctx.showing ? 'true' : undefined}
            >
              <div className="tw:flex tw:items-center tw:gap-2">
                <span className="tw:font-semibold">v{v.number}</span>
                {isHead && (
                  <Badge variant="pill" color="green-inverse">
                    current version
                  </Badge>
                )}
                {v.number === ctx.showing && (
                  <span className="tw:text-sm tw:text-muted-foreground">showing</span>
                )}
                {menu.length > 0 && (
                  <span className="tw:ml-auto">
                    <OverflowMenu
                      label={`Actions for v${v.number}`}
                      items={menu}
                      variant="invisible"
                    />
                  </span>
                )}
              </div>
              {v.note?.trim() && <span>{v.note.trim()}</span>}
              <span className="tw:text-sm tw:text-muted-foreground">
                {[
                  v.author_name,
                  versionWhen(v),
                  v.base_version ? `based on v${v.base_version}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
              <div className="tw:flex tw:flex-wrap tw:gap-2 tw:pt-1">
                {v.number !== ctx.showing && (
                  <Button variant="secondary" size="small" onClick={() => ctx.onView(v.number)}>
                    View
                  </Button>
                )}
                {ctx.head !== null && !isHead && (
                  <Button
                    variant="secondary"
                    size="small"
                    onClick={() =>
                      ctx.onCompare(Math.min(v.number, ctx.head!), Math.max(v.number, ctx.head!))
                    }
                  >
                    Compare with current version
                  </Button>
                )}
              </div>
            </li>
          )
        })}
      </ul>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Older versions stay readable. The current version is the one readers see.
      </p>
      {pending && (
        <ConfirmAction
          open
          title={
            pending.kind === 'pin'
              ? `Make v${pending.number} the current version?`
              : `Delete v${pending.number}?`
          }
          body={
            pending.kind === 'pin'
              ? 'Readers see this version until you change it again.'
              : 'This cannot be undone.'
          }
          confirmLabel={pending.kind === 'pin' ? 'Make current' : 'Delete'}
          busy={act.isPending}
          tone={pending.kind === 'pin' ? 'primary' : 'danger'}
          error={act.error instanceof Error ? act.error.message : undefined}
          onCancel={() => {
            act.reset()
            setPending(null)
          }}
          onConfirm={() => act.mutate(pending)}
        />
      )}
    </div>
  )
}

async function readText(api: ApiClient, id: string, version: number): Promise<string> {
  const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/content', {
    params: {
      path: { artifact_id: id },
      query: { version, representation: 'source', limit: 200000 },
    },
  } as never)
  if (error || !response.ok) throw new Error('This version couldn’t be read.')
  const body = data as unknown as { content?: string; truncated?: boolean }
  return body.content ?? ''
}

export function CompareDialog({
  ctx,
  pair,
  onClose,
}: {
  ctx: VersionsContext
  pair: { from: number; to: number }
  onClose: () => void
}) {
  const fromId = useId()
  const toId = useId()
  const syncId = useId()
  const [from, setFrom] = useState(pair.from)
  const [to, setTo] = useState(pair.to)
  const [tab, setTab] = useState<'changes' | 'side'>('changes')
  const [together, setTogether] = useState(true)
  const a = Math.min(from, to)
  const b = Math.max(from, to)
  const same = a === b
  const diff = useQuery({
    queryKey: [...VIEWER_KEYS.versions(ctx.id), 'diff', a, b],
    queryFn: async () => {
      const { data, error, response } = await ctx.api.GET(
        '/api/artifacts/{artifact_id}/diff/{spec}',
        {
          params: { path: { artifact_id: ctx.id, spec: `${a}..${b}` }, query: { fmt: 'json' } },
        } as never,
      )
      if (error || !response.ok) throw new Error('These versions couldn’t be compared.')
      return data as unknown as Diff
    },
    enabled: !same,
  })
  const texts = useQuery({
    queryKey: [...VIEWER_KEYS.versions(ctx.id), 'texts', a, b],
    queryFn: async () => {
      const [before, after] = await Promise.all([
        readText(ctx.api, ctx.id, a),
        readText(ctx.api, ctx.id, b),
      ])
      return { before, after }
    },
    enabled: !same && tab === 'changes',
  })
  const frames = useRef<{ left: HTMLIFrameElement | null; right: HTMLIFrameElement | null }>({
    left: null,
    right: null,
  })
  useEffect(() => {
    if (tab !== 'side' || !together) return
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: string; ratio?: number } | null
      if (!data || data.type !== 'agnes-embed-scroll') return
      const { left, right } = frames.current
      const other =
        left && event.source === left.contentWindow
          ? right
          : right && event.source === right.contentWindow
            ? left
            : null
      other?.contentWindow?.postMessage(
        { type: 'agnes-embed-scroll-to', ratio: Number(data.ratio) || 0 },
        '*',
      )
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [tab, together])
  const items = [...ctx.versions]
    .sort((x, y) => y.number - x.number)
    .map((v) => ({ value: String(v.number), label: `v${v.number}` }))
  const stats = diff.data?.stats
  const queries = diff.data?.queries_diff as
    | {
        changed?: boolean
        unified?: string | null
        queries?: { added?: string[]; removed?: string[]; changed?: string[] } | null
      }
    | undefined
  return (
    <DialogShell
      open
      size="large"
      title="Compare versions"
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-3">
        <FormGroup>
          <Label htmlFor={fromId}>From</Label>
          <Select
            id={fromId}
            items={items}
            value={String(from)}
            onValueChange={(v) => setFrom(Number(v))}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={toId}>To</Label>
          <Select
            id={toId}
            items={items}
            value={String(to)}
            onValueChange={(v) => setTo(Number(v))}
          />
        </FormGroup>
        <Segmented
          type="single"
          size="small"
          aria-label="How to compare"
          value={tab}
          onValueChange={(v: string) => v && setTab(v as 'changes' | 'side')}
        >
          <Segmented.Item value="changes">Changes</Segmented.Item>
          <Segmented.Item value="side">Side by side</Segmented.Item>
        </Segmented>
        {stats && !same && (
          <span className="tw:text-sm tw:text-muted-foreground">
            +{stats.added ?? 0} −{stats.removed ?? 0} lines · comparing the{' '}
            {diff.data?.kind === 'markdown' ? 'Markdown source' : 'built HTML'}
          </span>
        )}
      </div>
      {same ? (
        <StateView state="empty" message="Pick two different versions." />
      ) : tab === 'changes' ? (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {texts.isPending ? (
            <StateView state="loading" message="Loading the two versions…" />
          ) : texts.isError ? (
            <StateView state="failed" message="These versions couldn’t be read." />
          ) : (
            <CodeBlock
              label={`v${a} → v${b}`}
              code={texts.data?.after ?? ''}
              compareTo={texts.data?.before ?? ''}
              wrap
            />
          )}
          {queries && (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <span className="tw:font-medium">Data queries</span>
              {!queries.changed ? (
                <span className="tw:text-sm tw:text-muted-foreground">
                  The data queries did not change.
                </span>
              ) : typeof queries.unified === 'string' ? (
                <CodeBlock label="Data queries diff" code={queries.unified} />
              ) : (
                <span className="tw:text-sm tw:text-muted-foreground">
                  {[
                    ['Added', queries.queries?.added],
                    ['Removed', queries.queries?.removed],
                    ['Changed', queries.queries?.changed],
                  ]
                    .filter(([, names]) => Array.isArray(names) && names.length > 0)
                    .map(([label, names]) => `${String(label)}: ${(names as string[]).join(', ')}`)
                    .join(' · ') || 'The data queries changed.'}
                </span>
              )}
            </div>
          )}
        </div>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <Checkbox id={syncId} checked={together} onCheckedChange={(v) => setTogether(v === true)}>
            Scroll together
          </Checkbox>
          <div className="tw:flex tw:flex-wrap tw:gap-3" style={{ minHeight: '60vh' }}>
            {[a, b].map((n, i) => (
              <div
                key={n}
                className="tw:flex tw:flex-col tw:gap-1"
                style={{ flex: '1 1 320px', minHeight: '50vh' }}
              >
                <span className="tw:text-sm tw:font-medium">v{n}</span>
                <ArtifactFrame
                  title={`Version ${n}`}
                  seed={`${ctx.id}-${n}`}
                  openHref={ctx.url ? `${ctx.url}/v/${n}` : null}
                  loadKey={`${n}:${i === 0 ? b : a}`}
                  load={() => embedSrc(ctx.api, { id: ctx.id, url: ctx.url }, n, i === 0 ? b : a)}
                  onFrame={(node) => {
                    frames.current[i === 0 ? 'left' : 'right'] = node
                  }}
                  style={{ flex: '1 1 auto' }}
                />
              </div>
            ))}
          </div>
        </div>
      )}
    </DialogShell>
  )
}
