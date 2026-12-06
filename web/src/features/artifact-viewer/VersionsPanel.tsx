import { humanError } from '../../api/errorMessages'
import { Button, Label, Select } from '@keboola/design'
import { Check, ChevronDown, ChevronUp } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import {
  ArtifactFrame,
  CodeBlock,
  ConfirmAction,
  IconButton,
  ListRow,
  OverflowMenu,
  Segmented,
  SettingGroup,
  StateView,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { copyText } from '../../patterns/useCopy'
import { accessRequestHref, embedSrc } from './embed'
import { useMotionEnv } from '../../patterns/motion/motionEnv'
import { VIEWER_KEYS, type VersionRow } from './api'
import { versionWhen } from './bar'
import { pluralize } from '../../patterns/pluralize'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { EmbedPlayerDialog } from '../artifact-embeds/EmbedPlayerDialog'
import { useEmbedPlayer } from '../artifact-embeds/useEmbedPlayer'
import { readerOrigin } from './frames'

type Diff = components['schemas']['ArtifactDiffJson']

export interface VersionsContext {
  api: ApiClient
  id: string
  url: string | null
  manage: boolean
  trashed: boolean
  head: number | null
  readerVersion?: number | null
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
        p.kind === 'pin'
          ? `Version ${p.number} is now the current version`
          : `Deleted version ${p.number}`,
      )
      setPending(null)
      void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', ctx.id] })
      void queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.contentsPages(ctx.id) })
    },
  })
  const sorted = [...ctx.versions].sort((a, b) => b.number - a.number)
  if (sorted.length === 0) return <StateView state="empty" message="No versions yet." />
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <div className="tw:flex tw:flex-col tw:gap-1">
        {sorted.map((v) => {
          const isHead = v.number === ctx.head
          const compare =
            ctx.head !== null && !isHead
              ? () => ctx.onCompare(Math.min(v.number, ctx.head!), Math.max(v.number, ctx.head!))
              : null
          const link = versionLink(ctx.url, v.number)
          const menu = [
            ...(link && !ctx.trashed
              ? [
                  {
                    label: 'Copy link to this version',
                    onSelect: () => void copyText(link, { copied: `Link to v${v.number} copied` }),
                  },
                ]
              : []),
            ...(ctx.manage && !ctx.trashed && !isHead
              ? [
                  {
                    label: 'Make current version',
                    onSelect: () => setPending({ kind: 'pin', number: v.number }),
                  },
                ]
              : []),
            ...(ctx.manage && !ctx.trashed
              ? [
                  {
                    label: 'Delete',
                    danger: true,
                    separator: true,
                    onSelect: () => setPending({ kind: 'delete', number: v.number }),
                  },
                ]
              : []),
          ]
          return (
            <ListRow
              key={v.number}
              mark={isHead ? <Check aria-hidden size={16} /> : <span aria-hidden />}
              title={`Version ${v.number}${v.note?.trim() ? ` · ${v.note.trim()}` : ''}`}
              sub={[
                isHead ? 'Current version' : null,
                ctx.manage && !isHead && v.number === ctx.readerVersion
                  ? 'Readers see this version'
                  : null,
                v.author_name,
                versionWhen(v),
                v.base_version ? `based on v${v.base_version}` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
              selected={v.number === ctx.showing}
              onClick={() => ctx.onView(v.number)}
              aria-label={`Show version ${v.number}`}
              action={
                compare || menu.length > 0 ? (
                  <span className="tw:inline-flex tw:items-center tw:gap-1">
                    {compare && (
                      <Button
                        type="button"
                        variant="invisible"
                        size="small"
                        aria-label={`Compare version ${v.number} with the current version`}
                        onClick={(event) => {
                          event.stopPropagation()
                          compare()
                        }}
                      >
                        Compare
                      </Button>
                    )}
                    {menu.length > 0 && (
                      <OverflowMenu
                        label={`Actions for version ${v.number}`}
                        items={menu}
                        variant="invisible"
                      />
                    )}
                  </span>
                ) : undefined
              }
            />
          )
        })}
      </div>
      {sorted.length === 1 && (
        <p style={{ margin: 0, fontSize: 13, color: 'var(--ds-text-muted)' }}>
          This is the only version. Once a newer one is published, Compare shows what changed.
        </p>
      )}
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
          error={act.error instanceof Error ? humanError(act.error) : undefined}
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

export function versionLink(url: string | null, n: number): string | null {
  if (!url) return null
  return `${url.replace(/\/+$/, '')}/v/${n}`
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

function versionHeading(v: VersionRow | undefined, n: number, head: number | null): string {
  return [`Version ${n}`, n === head ? 'current' : null, v?.author_name, v ? versionWhen(v) : null]
    .filter(Boolean)
    .join(' · ')
}

export function CompareView({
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
  const scheme = useMotionEnv().dark ? 'dark' : 'light'
  const [from, setFrom] = useState(pair.from)
  const [to, setTo] = useState(pair.to)
  const [tab, setTab] = useState<'side' | 'source'>('side')
  const [counts, setCounts] = useState<{ left: number | null; right: number | null }>({
    left: null,
    right: null,
  })
  const root = useRef<HTMLElement | null>(null)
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
    enabled: !same && tab === 'source',
  })
  const frames = useRef<{ left: HTMLIFrameElement | null; right: HTMLIFrameElement | null }>({
    left: null,
    right: null,
  })
  const [embedsOn] = useState(() => artifactEmbedsOn())
  const player = useEmbedPlayer({ enabled: embedsOn, readerOrigin: readerOrigin(ctx.url) })
  const { frameRef: playerFrame } = player
  const playing = useRef(false)
  playing.current = player.state !== null
  const frameRefs = useMemo(() => {
    const side = (key: 'left' | 'right') => {
      const register = playerFrame(key)
      return (node: HTMLIFrameElement | null) => {
        frames.current[key] = node
        register(node)
      }
    }
    return { left: side('left'), right: side('right') }
  }, [playerFrame])
  useEffect(() => {
    setCounts({ left: null, right: null })
  }, [a, b])
  useEffect(() => {
    root.current?.focus()
  }, [])
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented && !playing.current) onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])
  useEffect(() => {
    if (tab !== 'side') return
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: string; ratio?: number; count?: number } | null
      const { left, right } = frames.current
      if (!data) return
      if (data.type === 'agnes-embed-diff-count') {
        const side =
          right && event.source === right.contentWindow
            ? 'right'
            : left && event.source === left.contentWindow
              ? 'left'
              : null
        if (side) setCounts((c) => ({ ...c, [side]: Number(data.count) || 0 }))
        return
      }
      if (data.type !== 'agnes-embed-scroll') return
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
  }, [tab])
  const count =
    counts.left === null || counts.right === null ? null : Math.max(counts.left, counts.right)
  const step = (dir: 1 | -1) => {
    const side = (counts.right ?? 0) > 0 ? 'right' : 'left'
    frames.current[side]?.contentWindow?.postMessage({ type: 'agnes-embed-diff-step', dir }, '*')
  }
  const items = [...ctx.versions]
    .sort((x, y) => y.number - x.number)
    .map((v) => ({ value: String(v.number), label: `Version ${v.number}` }))
  const row = (n: number) => ctx.versions.find((v) => v.number === n)
  const stats = diff.data?.stats
  const queries = diff.data?.queries_diff as
    | {
        changed?: boolean
        unified?: string | null
        queries?: { added?: string[]; removed?: string[]; changed?: string[] } | null
      }
    | undefined
  return (
    <section
      ref={root}
      tabIndex={-1}
      aria-label="Compare versions"
      className="tw:flex tw:flex-col"
      style={{ height: '100%', minHeight: 0, outline: 'none' }}
    >
      <div
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-3"
        style={{ padding: '10px 16px', borderBottom: '1px solid var(--ds-border-light)' }}
      >
        <span className="tw:font-semibold">Compare</span>
        <Label htmlFor={fromId} className="tw:sr-only">
          From
        </Label>
        <div style={{ width: 150 }}>
          <Select
            id={fromId}
            items={items}
            value={String(from)}
            onValueChange={(v) => setFrom(Number(v))}
          />
        </div>
        <span aria-hidden className="tw:text-muted-foreground">
          →
        </span>
        <Label htmlFor={toId} className="tw:sr-only">
          To
        </Label>
        <div style={{ width: 150 }}>
          <Select
            id={toId}
            items={items}
            value={String(to)}
            onValueChange={(v) => setTo(Number(v))}
          />
        </div>
        {tab === 'side' && !same && count !== null && (
          <span className="tw:flex tw:items-center tw:gap-1 tw:text-sm tw:text-muted-foreground">
            <span role="status">
              {count === 0 ? 'No text changes' : pluralize(count, 'change')}
            </span>
            {count > 0 && (
              <>
                <IconButton
                  label="Previous change"
                  variant="invisible"
                  size="icon-sm"
                  onClick={() => step(-1)}
                >
                  <ChevronUp aria-hidden size={16} />
                </IconButton>
                <IconButton
                  label="Next change"
                  variant="invisible"
                  size="icon-sm"
                  onClick={() => step(1)}
                >
                  <ChevronDown aria-hidden size={16} />
                </IconButton>
              </>
            )}
          </span>
        )}
        {tab === 'source' && stats && (
          <span className="tw:text-sm tw:text-muted-foreground">
            {`+${stats.added ?? 0} −${stats.removed ?? 0} lines`}
          </span>
        )}
        <span className="tw:flex-1" />
        <Segmented
          type="single"
          size="small"
          aria-label="How to compare"
          value={tab}
          onValueChange={(v: string) => v && setTab(v as 'side' | 'source')}
        >
          <Segmented.Item value="side">Side by side</Segmented.Item>
          <Segmented.Item value="source">Source</Segmented.Item>
        </Segmented>
        <Button size="small" variant="secondary" onClick={onClose}>
          Done
        </Button>
      </div>
      {same ? (
        <StateView size="page" state="empty" message="Pick two different versions." />
      ) : tab === 'side' ? (
        <div
          className="tw:grid tw:md:grid-cols-2"
          style={{ flex: 1, minHeight: 0, gap: 1, background: 'var(--ds-border-light)' }}
        >
          {[a, b].map((n, i) => (
            <div
              key={n}
              className="tw:flex tw:flex-col"
              style={{ minHeight: 0, background: 'var(--ds-surface)' }}
            >
              <div className="tw:text-sm tw:text-muted-foreground" style={{ padding: '8px 16px' }}>
                {versionHeading(row(n), n, ctx.head)}
              </div>
              <div
                style={{
                  flex: 1,
                  minHeight: 0,
                  display: 'grid',
                  gridTemplateRows: 'minmax(0, 1fr)',
                }}
              >
                <ArtifactFrame
                  bare
                  title={`Version ${n}`}
                  seed={`${ctx.id}-${n}`}
                  openHref={ctx.url ? `${ctx.url}/v/${n}` : null}
                  accessHref={accessRequestHref(ctx.url)}
                  loadKey={`${n}:${i === 0 ? b : a}`}
                  load={async () => {
                    const src = await embedSrc(
                      ctx.api,
                      { id: ctx.id, url: ctx.url },
                      n,
                      i === 0 ? b : a,
                      { scheme },
                    )
                    return src ? `${src}&pill=0` : src
                  }}
                  onFrame={frameRefs[i === 0 ? 'left' : 'right']}
                />
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div
          className="tw:flex tw:flex-col tw:gap-3"
          style={{ flex: 1, overflow: 'auto', padding: 16 }}
        >
          {texts.isPending ? (
            <StateView state="loading" message="Loading the two versions…" />
          ) : texts.isError ? (
            <StateView
              state="failed"
              message="These versions couldn’t be read."
              action={
                <Button variant="secondary" size="small" onClick={() => void texts.refetch()}>
                  Try again
                </Button>
              }
            />
          ) : (
            <CodeBlock
              label={[
                `Version ${a} → ${b}`,
                diff.data?.kind === 'markdown' ? 'Markdown source' : 'built HTML',
              ]
                .filter(Boolean)
                .join(' · ')}
              code={texts.data?.after ?? ''}
              compareTo={texts.data?.before ?? ''}
              wrap
            />
          )}
          {queries && (
            <SettingGroup title="Data queries">
              {!queries.changed ? (
                <StateView state="empty" message="The data queries did not change." />
              ) : typeof queries.unified === 'string' ? (
                <CodeBlock label="Data queries diff" code={queries.unified} />
              ) : (
                <StateView
                  state="empty"
                  message={
                    [
                      ['Added', queries.queries?.added],
                      ['Removed', queries.queries?.removed],
                      ['Changed', queries.queries?.changed],
                    ]
                      .filter(([, names]) => Array.isArray(names) && names.length > 0)
                      .map(
                        ([label, names]) => `${String(label)}: ${(names as string[]).join(', ')}`,
                      )
                      .join(' · ') || 'The data queries changed.'
                  }
                />
              )}
            </SettingGroup>
          )}
        </div>
      )}
      <EmbedPlayerDialog player={player} />
    </section>
  )
}
