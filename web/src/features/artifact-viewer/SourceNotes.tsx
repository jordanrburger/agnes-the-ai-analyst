import { Button, ButtonInline } from '@keboola/design'
import { CircleSmallIcon } from '@keboola/design/icons'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { type ReactNode, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { AppLink, SectionTitle, StateView, Timestamp } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { BpMark, BpSentence } from './bridge'

export type { BpMark } from './bridge'

export type SourceCard = components['schemas']['BrainSourceCardOut']

export const SOURCE_PANEL = 'source'

const SAME_LINE_PX = 12
const DOT_STEP_PX = 18
const LINE_NUDGE_PX = 3
const GUTTER_PX = 4
const EDGE_ROOM_PX = 24
const DOT_PX = 24
const DOTS_PER_ROW = 4
const RING_STYLE = { stroke: 'var(--ds-surface)' }

export function sourceTitle(count: number): string {
  return `From memory · ${pluralize(count, 'source')}`
}

export interface PlacedMark {
  sid: string
  number: number
  y: number
  column: number
  rowDots: number
}

export function placeMarks(marks: readonly BpMark[], scrollY: number): PlacedMark[] {
  const sorted = marks
    .map((mark, index) => ({ ...mark, number: index + 1 }))
    .sort((a, b) => a.top - b.top || a.number - b.number)
  const placed: (PlacedMark & { row: string })[] = []
  const perRow = new Map<string, number>()
  let lineTop = Number.NEGATIVE_INFINITY
  let line = 0
  let onLine = 0
  for (const mark of sorted) {
    if (mark.top - lineTop < SAME_LINE_PX) onLine += 1
    else {
      lineTop = mark.top
      line += 1
      onLine = 0
    }
    const row = Math.floor(onLine / DOTS_PER_ROW)
    const key = `${line}:${row}`
    perRow.set(key, (perRow.get(key) ?? 0) + 1)
    placed.push({
      sid: mark.sid,
      number: mark.number,
      y: mark.top - scrollY + row * DOT_STEP_PX,
      column: onLine % DOTS_PER_ROW,
      rowDots: 0,
      row: key,
    })
  }
  return placed.map(({ row, ...mark }) => ({ ...mark, rowDots: perRow.get(row) ?? 1 }))
}

function dotLeft(edge: number | null, column: number, rowDots: number): string {
  const last = `calc(100% - ${EDGE_ROOM_PX + (rowDots - 1 - column) * DOT_STEP_PX}px)`
  return edge === null ? last : `min(${edge + GUTTER_PX + column * DOT_STEP_PX}px, ${last})`
}

function MarginDot({ top, left, children }: { top: number; left: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement | null>(null)
  useLayoutEffect(() => {
    const node = box.current
    if (!node) return
    node.style.top = `${top}px`
    node.style.left = left
  }, [top, left])
  return (
    <div ref={box} className="tw:pointer-events-auto tw:absolute">
      {children}
    </div>
  )
}

export function SourceNoteMargin({
  marks,
  scrollY,
  onOpen,
  edge = null,
  active = null,
  viewHeight = Number.POSITIVE_INFINITY,
}: {
  marks: BpMark[]
  scrollY: number
  onOpen: (sid: string) => void
  edge?: number | null
  active?: string | null
  viewHeight?: number
}) {
  return (
    <>
      {placeMarks(marks, scrollY).map((mark) => {
        const top = mark.y - LINE_NUDGE_PX
        const inView = top + DOT_PX > 0 && top < viewHeight
        return (
          <MarginDot
            key={`${mark.sid}:${mark.number}`}
            top={top}
            left={dotLeft(edge, mark.column, mark.rowDots)}
          >
            <Button
              variant="invisible"
              size="icon-xs"
              aria-label={`Source of sentence ${mark.number}`}
              aria-pressed={active === mark.sid}
              tabIndex={inView ? undefined : -1}
              onClick={() => onOpen(mark.sid)}
            >
              <CircleSmallIcon
                aria-hidden
                fill="currentColor"
                strokeWidth={3}
                style={RING_STYLE}
                className={active === mark.sid ? 'tw:text-primary' : 'tw:text-muted-foreground'}
              />
            </Button>
          </MarginDot>
        )
      })}
    </>
  )
}

export class ScrollFeed {
  private y = 0
  private readonly listeners = new Set<() => void>()

  set(y: number) {
    if (y === this.y) return
    this.y = y
    for (const listener of this.listeners) listener()
  }

  get = () => this.y

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }
}

export function SourceNoteLayer({
  feed,
  ...margin
}: {
  feed: ScrollFeed
  marks: BpMark[]
  onOpen: (sid: string) => void
  edge: number | null
  active: string | null
}) {
  const scrollY = useSyncExternalStore(feed.subscribe, feed.get, feed.get)
  const box = useRef<HTMLDivElement | null>(null)
  const [viewHeight, setViewHeight] = useState(Number.POSITIVE_INFINITY)
  useLayoutEffect(() => {
    const node = box.current
    if (!node) return
    const measure = () => setViewHeight(node.clientHeight || Number.POSITIVE_INFINITY)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [])
  return (
    <div ref={box} className="tw:absolute tw:inset-0">
      <SourceNoteMargin {...margin} scrollY={scrollY} viewHeight={viewHeight} />
    </div>
  )
}

const unseen = (error: unknown) => error instanceof ApiError && error.status === 404

export function useSourceCard(
  api: ApiClient,
  artifactId: string,
  sid: string | null,
  revision: number | null,
  head: number | null = null,
) {
  const wanted = revision ?? head
  return useQuery({
    queryKey: ['brain-pages', 'source', artifactId, sid ?? '', wanted ?? 'head'] as const,
    queryFn: () =>
      unwrap(
        api.GET('/api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}', {
          params: {
            path: { artifact_id: artifactId, sentence_id: sid ?? '' },
            ...(wanted === null ? {} : { query: { revision: wanted } }),
          },
        }),
      ),
    enabled: sid !== null,
    retry: (count, error) => !unseen(error) && count < 1,
  })
}

export function useBrainSentences(
  api: ApiClient,
  artifactId: string | null,
  revision: number | null,
  head: number | null = null,
) {
  const wanted = revision ?? head
  return useQuery({
    queryKey: ['brain-pages', 'sentences', artifactId ?? '', wanted ?? 'head'] as const,
    queryFn: async (): Promise<BpSentence[]> =>
      (
        await unwrap(
          api.GET('/api/brain-pages/pages/{artifact_id}/sentences', {
            params: {
              path: { artifact_id: artifactId ?? '' },
              ...(wanted === null ? {} : { query: { revision: wanted } }),
            },
          }),
        )
      ).sentences,
    enabled: artifactId !== null,
    retry: (count, error) => !unseen(error) && count < 1,
  })
}

export function SourceCardPanel({ query }: { query: UseQueryResult<SourceCard> }) {
  if (query.isPending) return <StateView state="loading" message="Loading the sources…" />
  if (query.isError && !unseen(query.error))
    return (
      <StateView
        state="failed"
        message="The sources of this sentence didn’t load."
        action={<ButtonInline onClick={() => void query.refetch()}>Try again</ButtonInline>}
      />
    )
  const sources = query.data?.sources ?? []
  const review = query.data?.review_url ?? null
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {sources.length === 0 ? (
        <StateView state="empty" message="No source you can see" />
      ) : (
        <>
          <SectionTitle>{sourceTitle(sources.length)}</SectionTitle>
          {sources.map((source, index) => (
            <div key={index} className="tw:flex tw:flex-col tw:gap-1">
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                <span>{source.who || 'Someone'}</span>
                {source.when && (
                  <>
                    {' · '}
                    <Timestamp value={source.when} />
                  </>
                )}
              </p>
              {source.their_words && <p className="tw:m-0 tw:text-sm">“{source.their_words}”</p>}
              {source.conversation_url && (
                <p className="tw:m-0 tw:text-sm">
                  <AppLink href={source.conversation_url}>Open conversation</AppLink>
                </p>
              )}
            </div>
          ))}
        </>
      )}
      {review && (
        <p className="tw:m-0 tw:text-sm">
          <AppLink href={review}>Review in Brain</AppLink>
        </p>
      )}
    </div>
  )
}
