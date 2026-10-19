import {
  Fragment,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { Avatar, Button, ButtonInline, HoverCard, Popover } from '@keboola/design'
import { AppLink, DebouncedSearchInput, KindTile, type QuietRowActions } from '../../patterns'
import { ResourceChip, type ResourceKind } from '../../patterns/ResourceChip'
import { agentsState } from './AgentsUseIt'
import {
  cardAttention,
  connectionLogo,
  EntryMark,
  glyphOf,
  toneOf,
  type ColumnContext,
} from './columns'
import { displayName, isOrganizationOwner } from './display'
import { LibraryOrbit, orbitItems, prefersReducedMotion } from './LibraryOrbit'
import { tabOfSection } from './state'
import { isChild, isFolder, IN_STACK, type Entry, type ViewId } from './types'

const PICKS = 3
const CARD_NAMES = 5

export interface LibraryHomeProps {
  entries: readonly Entry[]
  ctx: ColumnContext
  brand: string
  q: string | undefined
  picks: number
  searchRef: RefObject<HTMLInputElement | null>
  cardActions: QuietRowActions<Entry>
  onSearch: (q: string) => void
  onDetails: (entry: Entry) => void
  onOpenView: (view: ViewId) => void
}

const people = (entry: Entry) => entry.page.usage?.installed ?? 0

export function skillsToAdd(entries: readonly Entry[], picks = PICKS): Entry[] {
  return entries
    .filter((e) => tabOfSection(e.section.key) === 'skills')
    .filter((e) => {
      const state = agentsState(e)
      return state.mode === 'toggle' && !state.on
    })
    .sort((a, b) => people(b) - people(a) || displayName(a).localeCompare(displayName(b)))
    .slice(0, picks)
}

export function needsSignIn(entries: readonly Entry[]): Entry[] {
  return entries.filter((e) => e.section.key === 'mcp_source' && cardAttention(e) !== '')
}

export interface LedgerItem {
  name: string
  ready?: boolean
  entry?: Entry
}

export interface LedgerColumn {
  view: ViewId
  count: number
  of?: number
  label: string
  lead: string
  link: string
  items: LedgerItem[]
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

const CHIP_KIND: Partial<Record<LedgerColumn['view'], ResourceKind>> = {
  data: 'data',
  files: 'collection',
  skills: 'skill',
  connections: 'connection',
  apps: 'app',
}

export function ledger(entries: readonly Entry[]): LedgerColumn[] {
  const top = entries.filter((e) => !isChild(e))
  const inView = (view: ViewId) => top.filter((e) => tabOfSection(e.section.key) === view)
  const names = (rows: Entry[]) =>
    rows.slice(0, CARD_NAMES).map((e) => ({ name: displayName(e), entry: e }))
  const skills = inView('skills').filter(
    (e) => e.page.stack_state === IN_STACK && e.page.requirement !== 'required',
  )
  const data = inView('data')
  const files = inView('files')
  const connections = inView('connections')
  const ready = connections.filter((e) => cardAttention(e) === '')
  const apps = inView('apps')
  const out: LedgerColumn[] = [
    {
      view: 'data',
      count: data.length,
      label: data.length === 1 ? 'Data source' : 'Data sources',
      lead: 'answer from',
      link: `${plural(data.length, 'data source', 'data sources')}`,
      items: names(data),
    },
    {
      view: 'files',
      count: files.length,
      label: files.length === 1 ? 'Document' : 'Documents',
      lead: 'read',
      link: `${plural(files.length, 'document', 'documents')}`,
      items: names(files),
    },
    {
      view: 'skills',
      count: skills.length,
      label: skills.length === 1 ? 'Skill on' : 'Skills on',
      lead: 'follow',
      link: `${plural(skills.length, 'skill', 'skills')}`,
      items: names(skills),
    },
    {
      view: 'connections',
      count: ready.length,
      of: connections.length,
      label: 'Tools ready',
      lead: 'work in',
      link: `${plural(ready.length, 'tool', 'tools')}`,
      items: [...ready, ...connections.filter((e) => !ready.includes(e))]
        .slice(0, CARD_NAMES)
        .map((e) => ({ name: displayName(e), ready: ready.includes(e), entry: e })),
    },
    {
      view: 'apps',
      count: apps.length,
      label: apps.length === 1 ? 'App' : 'Apps',
      lead: 'use',
      link: `${plural(apps.length, 'app', 'apps')}`,
      items: names(apps),
    },
  ]
  return out.filter((c) => c.count > 0 || (c.of ?? 0) > 0)
}

const FIRST_SENTENCE = /^(.+?[.!?])(\s|$)/

export function whatItDoes(entry: Entry): string {
  const own = entry.page.what_it_does?.trim()
  if (own) return own
  const text = (entry.description ?? '').replace(/\s+/g, ' ').trim()
  const first = FIRST_SENTENCE.exec(text)?.[1] ?? text
  return first.length > 140 ? `${first.slice(0, 137).trimEnd()}…` : first
}

export function tryAsking(entry: Entry): string {
  return entry.page.try_asking?.trim() ?? ''
}

export function kindLine(entry: Entry): string {
  const count = entry.page.skill_count
  const kind =
    entry.section.key === 'plugin'
      ? count
        ? `Bundle of ${plural(count, 'skill', 'skills')}`
        : 'Bundle of skills'
      : 'Skill'
  const owner = entry.page.owner_label
  if (entry.page.marketplace_builtin) return `${kind} · built in`
  if (owner === 'You') return `${kind} · by you`
  if (!owner || isOrganizationOwner(owner)) return `${kind} · your organization`
  return `${kind} · by ${owner}`
}

const DAY = 86_400_000

export function recentFromTeam(entries: readonly Entry[], now = Date.now(), n = 3): Entry[] {
  return entries
    .filter((e) => !isChild(e) && e.page.added_iso)
    .filter((e) => {
      const owner = e.page.owner_label
      return owner && owner !== 'You' && !isOrganizationOwner(owner)
    })
    .filter((e) => now - Date.parse(e.page.added_iso!) < 30 * DAY)
    .sort((a, b) => Date.parse(b.page.added_iso!) - Date.parse(a.page.added_iso!))
    .slice(0, n)
}

function ago(iso: string, now = Date.now()): string {
  const days = Math.floor((now - Date.parse(iso)) / DAY)
  if (days <= 0) return 'today'
  if (days === 1) return 'yesterday'
  if (days < 7) return `${days} days ago`
  if (days < 14) return 'last week'
  return `${Math.floor(days / 7)} weeks ago`
}

const plainClick = (event: MouseEvent) =>
  !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)

function SectionHead({
  title,
  hint,
  action,
  headingRef,
}: {
  title: string
  hint?: string
  action?: ReactNode
  headingRef?: RefObject<HTMLHeadingElement | null>
}) {
  return (
    <div className="library-home__head">
      <div>
        <h2 ref={headingRef} tabIndex={headingRef ? -1 : undefined}>
          {title}
        </h2>
        {hint && <p>{hint}</p>}
      </div>
      {action}
    </div>
  )
}

const KIND_NAME: Partial<Record<ViewId, string>> = {
  skills: 'Skill',
  data: 'Data',
  files: 'Document',
  connections: 'Tool',
  apps: 'App',
}

function kindName(entry: Entry): string {
  if (entry.section.key === 'plugin') return 'Bundle of skills'
  if (isFolder(entry)) return 'Folder'
  return KIND_NAME[tabOfSection(entry.section.key) ?? 'all'] ?? 'Item'
}

function authorOf(entry: Entry): string | null {
  const owner = entry.page.owner_label
  if (!owner || owner === 'You' || isOrganizationOwner(owner)) return null
  return owner
}

function SummaryCard({
  column: c,
  look,
  onOpenEntry,
  go,
}: {
  column: LedgerColumn
  look: { kind: ReturnType<typeof glyphOf>; tone: string | undefined } | null
  onOpenEntry: (entry: Entry) => (event: MouseEvent) => void
  go: (view: ViewId) => (event: MouseEvent) => void
}) {
  const total = c.of ?? c.count
  return (
    <div className="library-home__card-body">
      <div className="library-home__card-head">
        {look ? <KindTile kind={look.kind} tone={look.tone} size={32} /> : null}
        <span>
          <span className="library-home__card-number">
            {c.count}
            {c.of !== undefined && c.of !== c.count ? (
              <span className="library-home__of"> of {c.of}</span>
            ) : null}
          </span>
          <span className="library-home__label">{c.label}</span>
        </span>
      </div>
      {c.items.length > 0 && (
        <ul className="library-home__names">
          {c.items.map((item) => (
            <li key={item.name}>
              <ResourceChip
                kind={CHIP_KIND[c.view] ?? 'data'}
                glyph={item.entry ? glyphOf(item.entry) : undefined}
                logo={item.entry ? connectionLogo(item.entry) : undefined}
                name={item.name}
                size="sm"
                neutral
                state={item.ready === false ? 'warning' : 'ok'}
                stateLabel={
                  item.ready === false && item.entry
                    ? cardAttention(item.entry) || undefined
                    : undefined
                }
                href={item.entry ? `/library?sel=${encodeURIComponent(item.entry.key)}` : undefined}
                onClick={item.entry ? onOpenEntry(item.entry) : undefined}
              />
            </li>
          ))}
        </ul>
      )}
      <AppLink
        href={`/library?view=${c.view}`}
        className="library-home__card-link"
        onClick={go(c.view)}
      >
        See all {total} →
      </AppLink>
    </div>
  )
}

const ARRIVED_KEY = 'agnes.library-home.arrived'
const LEAVE_MS = 700

function useFirstVisit(ready: boolean): boolean {
  const [first] = useState(() => {
    try {
      return !prefersReducedMotion() && window.sessionStorage.getItem(ARRIVED_KEY) === null
    } catch {
      return false
    }
  })
  useEffect(() => {
    if (!ready) return
    try {
      window.sessionStorage.setItem(ARRIVED_KEY, '1')
    } catch {
      return
    }
  }, [ready])
  return first && ready
}

function useCanHover(): boolean {
  const [can] = useState(
    () =>
      typeof window === 'undefined' ||
      typeof window.matchMedia !== 'function' ||
      window.matchMedia('(hover: hover) and (pointer: fine)').matches,
  )
  return can
}

function Count({ value }: { value: number }) {
  const [changes, setChanges] = useState(0)
  const previous = useRef(value)
  useEffect(() => {
    if (previous.current === value) return
    previous.current = value
    setChanges((n) => n + 1)
  }, [value])
  return (
    <span key={changes} className={changes > 0 ? 'library-home__count--roll' : undefined}>
      {value}
    </span>
  )
}

interface Shown {
  entry: Entry
  leaving: boolean
}

function useLeaving(
  list: readonly Entry[],
  current: readonly Entry[],
  onGone: () => void,
): Shown[] {
  const previous = useRef(list)
  const timers = useRef<number[]>([])
  const gone = useRef(onGone)
  useEffect(() => {
    gone.current = onGone
  })
  const [leaving, setLeaving] = useState<ReadonlyMap<string, number>>(() => new Map())
  useLayoutEffect(() => {
    const now = new Set(list.map((e) => e.key))
    const left = previous.current
      .map((entry, index) => ({ key: entry.key, index }))
      .filter(({ key }) => !now.has(key))
    previous.current = list
    if (left.length === 0) return
    gone.current()
    if (prefersReducedMotion()) return
    setLeaving((m) => new Map([...m, ...left.map((g) => [g.key, g.index] as const)]))
    timers.current.push(
      window.setTimeout(() => {
        setLeaving((m) => {
          const next = new Map(m)
          left.forEach((g) => next.delete(g.key))
          return next
        })
      }, LEAVE_MS),
    )
  }, [list])
  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), [])
  const out: Shown[] = list.map((entry) => ({ entry, leaving: false }))
  ;[...leaving]
    .filter(([key]) => !list.some((e) => e.key === key))
    .sort((a, b) => a[1] - b[1])
    .forEach(([key, index]) => {
      const entry = current.find((e) => e.key === key)
      if (entry) out.splice(index, 0, { entry, leaving: true })
    })
  return out
}

function SummaryPhrase({
  column: c,
  canHover,
  card,
  onFocusChange,
  go,
}: {
  column: LedgerColumn
  canHover: boolean
  card: ReactNode
  onFocusChange: (open: boolean) => void
  go: (view: ViewId) => (event: MouseEvent) => void
}) {
  const phrase = (
    <>
      <Count value={c.count} />
      {c.link.replace(/^\d+/, '')}
    </>
  )
  if (!canHover)
    return (
      <Popover onOpenChange={onFocusChange}>
        <Popover.Trigger asChild>
          <ButtonInline
            type="button"
            variant="custom"
            color="custom"
            className="library-home__link library-home__phrase"
          >
            {phrase}
          </ButtonInline>
        </Popover.Trigger>
        <Popover.Content
          align="start"
          sideOffset={8}
          collisionPadding={16}
          className="library-home__card library-home__card--tap"
        >
          {card}
        </Popover.Content>
      </Popover>
    )
  return (
    <HoverCard openDelay={120} closeDelay={120} onOpenChange={onFocusChange}>
      <HoverCard.Trigger asChild>
        <AppLink
          href={`/library?view=${c.view}`}
          className="library-home__link"
          onClick={go(c.view)}
        >
          {phrase}
        </AppLink>
      </HoverCard.Trigger>
      <HoverCard.Content
        align="start"
        sideOffset={10}
        collisionPadding={16}
        className="library-home__card"
      >
        {card}
      </HoverCard.Content>
    </HoverCard>
  )
}

const rise = (i: number) => ({ ['--i' as string]: i })

export function LibraryHome({
  entries,
  brand,
  q,
  searchRef,
  cardActions,
  onSearch,
  onDetails,
  onOpenView,
}: LibraryHomeProps) {
  const arrive = useFirstVisit(entries.length > 0)
  const canHover = useCanHover()
  const picksHead = useRef<HTMLHeadingElement>(null)
  const [focusView, setFocusView] = useState<ViewId | null>(null)
  const signIn = needsSignIn(entries)
  const columns = ledger(entries)
  const said = columns.filter((c) => c.count > 0)
  const popular = useLeaving(skillsToAdd(entries, 4), entries, () => {
    const active = document.activeElement
    if (!active || active === document.body) picksHead.current?.focus()
  })
  const recent = recentFromTeam(entries, Date.now(), 4)
  const orbit = useMemo(() => orbitItems(entries), [entries])
  const top = entries.filter((e) => !isChild(e))
  const lookOf = (view: ViewId) => {
    const first = top.find((e) => tabOfSection(e.section.key) === view)
    return first ? { kind: glyphOf(first), tone: toneOf(first) } : null
  }
  const skillCount = top.filter((e) => tabOfSection(e.section.key) === 'skills').length
  const go = (view: ViewId) => (event: MouseEvent) => {
    if (!plainClick(event)) return
    event.preventDefault()
    onOpenView(view)
  }
  const open = (entry: Entry) => (event: MouseEvent) => {
    if (!plainClick(event)) return
    event.preventDefault()
    onDetails(entry)
  }
  const orbitLabel = `${brand} and ${plural(orbit.length, 'thing', 'things')} it can use${
    signIn.length > 0 ? `, ${plural(signIn.length, 'tool', 'tools')} waiting for your sign-in` : ''
  }`
  return (
    <div className={arrive ? 'library-home library-home--arrive' : 'library-home'}>
      <div className="library-home__search">
        <DebouncedSearchInput
          q={q}
          inputRef={searchRef}
          label="Search the library"
          placeholder="Search everything in the library…"
          onCommit={onSearch}
        />
      </div>
      <section className="library-home__hero" aria-label="Summary">
        <div className="library-home__lead" style={rise(0)}>
          <p className="library-home__sentence">
            {said.length === 0 ? (
              `You and ${brand} have nothing to work with yet. Add data, documents or skills to get started.`
            ) : (
              <>
                You and {brand} can{' '}
                {said.map((c, i) => (
                  <Fragment key={c.view}>
                    {i === 0 ? '' : i === said.length - 1 ? ' and ' : ', '}
                    {c.lead}{' '}
                    <SummaryPhrase
                      column={c}
                      canHover={canHover}
                      go={go}
                      onFocusChange={(open) =>
                        setFocusView((current) =>
                          open ? c.view : current === c.view ? null : current,
                        )
                      }
                      card={
                        <SummaryCard column={c} look={lookOf(c.view)} onOpenEntry={open} go={go} />
                      }
                    />
                  </Fragment>
                ))}
                .
              </>
            )}
          </p>
          {said.length > 0 && (
            <p className="library-home__scope">Each agent uses only what you attach to it.</p>
          )}
          {signIn.length > 0 && (
            <div className="library-home__attention">
              <span className="library-home__attention-text">
                <span className="library-home__dot" aria-hidden />
                <span>
                  <strong>
                    {signIn.length === 1
                      ? `${displayName(signIn[0]!)} needs your sign-in.`
                      : `${signIn.length} tools need your sign-in.`}
                  </strong>{' '}
                  Agents can&apos;t use {signIn.length === 1 ? 'it' : 'them'} until you do.
                </span>
              </span>
              <span className="library-home__actions">
                {signIn.map((entry) => (
                  <Button
                    key={entry.key}
                    variant="secondary"
                    size="small"
                    onClick={() => onDetails(entry)}
                  >
                    Sign in to {displayName(entry)}
                  </Button>
                ))}
              </span>
            </div>
          )}
        </div>
        {orbit.length > 0 && (
          <div className="library-home__visual" style={rise(1)}>
            <LibraryOrbit items={orbit} label={orbitLabel} highlight={focusView} />
          </div>
        )}
      </section>

      {(popular.length > 0 || recent.length > 0) && (
        <div className="library-home__lower" style={rise(2)}>
          {popular.length > 0 && (
            <section
              className="library-home__block library-home__block--wide"
              aria-label="Popular with your team"
            >
              <SectionHead
                title="Popular with your team"
                headingRef={picksHead}
                hint="Skills colleagues rely on that your agents don't have yet."
                action={
                  <AppLink
                    href="/library?view=skills"
                    className="library-home__link"
                    onClick={go('skills')}
                  >
                    All {skillCount} skills →
                  </AppLink>
                }
              />
              <ul className="library-home__picks">
                {popular.map(({ entry, leaving }) => {
                  const used = people(entry)
                  const author = authorOf(entry)
                  const by = author
                    ? `By ${author}`
                    : entry.page.marketplace_builtin
                      ? 'Built in'
                      : 'By your organization'
                  const usage =
                    used > 0
                      ? `${used} ${used === 1 ? 'person uses' : 'people use'} it`
                      : 'New to your team'
                  return (
                    <li
                      key={entry.key}
                      className={
                        leaving
                          ? 'library-home__pick library-home__pick--leaving'
                          : 'library-home__pick'
                      }
                      inert={leaving || undefined}
                    >
                      <span className="library-home__pick-top">
                        <EntryMark entry={entry} size={32} />
                        <span className="library-home__row-title">
                          <AppLink
                            href={`/library?view=skills&sel=${encodeURIComponent(entry.key)}`}
                            className="library-home__link"
                            onClick={open(entry)}
                          >
                            {displayName(entry)}
                          </AppLink>
                          <span className="library-home__kind">{kindName(entry)}</span>
                        </span>
                      </span>
                      <span className="library-home__row-text">{whatItDoes(entry)}</span>
                      <span className="library-home__pick-foot">
                        <span className="library-home__row-meta">
                          {author ? (
                            <Avatar user={{ name: author, email: undefined }} size={16} />
                          ) : null}
                          <span>
                            {by} · {usage}
                          </span>
                        </span>
                        <span data-row-activate-ignore="true">
                          {cardActions.quick?.(entry, 'cards')}
                        </span>
                      </span>
                    </li>
                  )
                })}
              </ul>
            </section>
          )}
          {recent.length > 0 && (
            <section
              className="library-home__block library-home__block--side"
              aria-label="Recently added by your team"
            >
              <SectionHead title="Recently added by your team" hint="In the last 30 days." />
              <ul className="library-home__rows">
                {recent.map((entry) => (
                  <li key={entry.key} className="library-home__row">
                    <EntryMark entry={entry} size={32} />
                    <span className="library-home__row-main">
                      <span className="library-home__row-title">
                        <AppLink
                          href={`/library?sel=${encodeURIComponent(entry.key)}`}
                          className="library-home__link"
                          onClick={open(entry)}
                        >
                          {displayName(entry)}
                        </AppLink>
                        <span className="library-home__kind">{kindName(entry)}</span>
                      </span>
                      <span className="library-home__row-meta">
                        <span>
                          Added by {entry.page.owner_label} · {ago(entry.page.added_iso!)}
                        </span>
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </div>
  )
}
