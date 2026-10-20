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
import { Button, ButtonInline, HoverCard, Kbd, Popover } from '@keboola/design'
import { ArrowRightIcon, CheckIcon, PlusIcon, UsersIcon } from '@keboola/design/icons'
import {
  AppLink,
  DebouncedSearchInput,
  IndexCardLink,
  KindTile,
  ListRow,
  OverflowMenu,
  relativeAgo,
  type QuietRowActions,
} from '../../patterns'
import { ResourceChip, type ResourceKind } from '../../patterns/ResourceChip'
import { agentsState } from './AgentsUseIt'
import {
  cardAttention,
  cardKind,
  connectionLogo,
  connectionMark,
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
  brand: string
  branded?: boolean
  ctx: ColumnContext
  q: string | undefined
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
  noun: string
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
      noun: data.length === 1 ? 'data source' : 'data sources',
      items: names(data),
    },
    {
      view: 'files',
      count: files.length,
      label: files.length === 1 ? 'Document' : 'Documents',
      noun: files.length === 1 ? 'document' : 'documents',
      items: names(files),
    },
    {
      view: 'skills',
      count: skills.length,
      label: skills.length === 1 ? 'Skill on' : 'Skills on',
      noun: skills.length === 1 ? 'skill' : 'skills',
      items: names(skills),
    },
    {
      view: 'connections',
      count: ready.length,
      of: connections.length,
      label: 'Tools ready',
      noun: ready.length === 1 ? 'tool' : 'tools',
      items: [...ready, ...connections.filter((e) => !ready.includes(e))]
        .slice(0, CARD_NAMES)
        .map((e) => ({ name: displayName(e), ready: ready.includes(e), entry: e })),
    },
    {
      view: 'apps',
      count: apps.length,
      label: apps.length === 1 ? 'App' : 'Apps',
      noun: apps.length === 1 ? 'app' : 'apps',
      items: names(apps),
    },
  ]
  return out.filter((c) => c.count > 0 || (c.of ?? 0) > 0)
}

const SENTENCE_GROUPS: { verb: string; views: ViewId[] }[] = [
  { verb: 'has access to', views: ['data', 'files'] },
  { verb: 'can work with', views: ['skills', 'connections', 'apps'] },
]

export function sentenceGroups(
  columns: readonly LedgerColumn[],
): { verb: string; columns: LedgerColumn[] }[] {
  return SENTENCE_GROUPS.map((group) => ({
    verb: group.verb,
    columns: columns.filter((c) => group.views.includes(c.view)),
  })).filter((group) => group.columns.length > 0)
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

const plainClick = (event: MouseEvent) =>
  !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)

function SectionHead({
  eyebrow,
  title,
  hint,
  action,
  headingRef,
}: {
  eyebrow?: string
  title: string
  hint?: string
  action?: ReactNode
  headingRef?: RefObject<HTMLHeadingElement | null>
}) {
  return (
    <div className="library-home__head">
      <div>
        {eyebrow && <p className="library-home__eyebrow">{eyebrow}</p>}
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
            <li key={item.entry?.key ?? item.name}>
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

function isAdded(entry: Entry): boolean {
  const state = agentsState(entry)
  return state.mode === 'toggle' && state.on
}

function usedBy(entry: Entry): string {
  const n = people(entry)
  if (n === 0) return 'New to your team'
  return `Used by ${n} ${n === 1 ? 'teammate' : 'teammates'}`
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
  onGone: (keys: readonly string[], remaining: number) => void,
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
    gone.current(
      left.map((g) => g.key),
      list.length,
    )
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
      {` ${c.noun}`}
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
  branded = false,
  ctx,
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
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target
      if (
        target instanceof Element &&
        target.closest('input, textarea, select, [contenteditable="true"]')
      )
        return
      event.preventDefault()
      searchRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [searchRef])
  const [focusView, setFocusView] = useState<ViewId | null>(null)
  const signIn = needsSignIn(entries)
  const columns = ledger(entries)
  const said = columns.filter((c) => c.count > 0)
  const toAdd = useMemo(() => skillsToAdd(entries, 3), [entries])
  const popular = useLeaving(toAdd, entries, (keys, remaining) => {
    const active = document.activeElement
    const inLeaving =
      active instanceof HTMLElement &&
      keys.some((key) => active.closest(`[data-pick-key="${CSS.escape(key)}"]`))
    if (active && active !== document.body && !inLeaving) return
    if (remaining > 0) picksHead.current?.focus()
    else searchRef.current?.focus()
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
    <div
      className={[
        'library-home',
        arrive && 'library-home--arrive',
        branded && 'library-home--brand',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <div className="library-home__search">
        <DebouncedSearchInput
          q={q}
          inputRef={searchRef}
          label="Search the library"
          placeholder="Search everything in the library…"
          onCommit={onSearch}
        />
        <Kbd className="library-home__kbd" aria-hidden>
          /
        </Kbd>
      </div>
      <section className="library-home__hero" aria-label="Summary">
        <div className="library-home__lead" style={rise(1)}>
          <p className="library-home__eyebrow">{brand} Library</p>
          <p className="library-home__sentence">
            {said.length === 0
              ? `${brand} has nothing to work with yet. Add data, documents or skills to get started.`
              : sentenceGroups(said).map((group, g) => (
                  <Fragment key={group.verb}>
                    {g === 0 ? `${brand} ` : ', and '}
                    {group.verb}{' '}
                    {group.columns.map((c, i) => (
                      <Fragment key={c.view}>
                        {i === 0 ? '' : i === group.columns.length - 1 ? ' and ' : ', '}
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
                            <SummaryCard
                              column={c}
                              look={lookOf(c.view)}
                              onOpenEntry={open}
                              go={go}
                            />
                          }
                        />
                      </Fragment>
                    ))}
                  </Fragment>
                ))}
            {said.length > 0 ? '.' : null}
          </p>
          {said.length > 0 && (
            <p className="library-home__scope">Each agent uses only what you attach to it.</p>
          )}
          <span className="library-home__cta">
            <Button variant="secondary" asChild>
              <AppLink href="/documentation/finding-data">
                Learn how agents use your data
                <ArrowRightIcon aria-hidden size={16} />
              </AppLink>
            </Button>
          </span>
        </div>
        {orbit.length > 0 && (
          <div className="library-home__visual" style={rise(2)}>
            <LibraryOrbit
              items={orbit}
              label={orbitLabel}
              highlight={focusView}
              floating={branded}
            />
          </div>
        )}
      </section>
      {signIn.length > 0 && (
        <section className="library-home__needs" aria-label="Needs your sign-in" style={rise(2)}>
          <span className="library-home__attention-text">
            <span className="library-home__dot" aria-hidden />
            <span>
              <strong>Connect your tools so agents can use them.</strong>{' '}
              {signIn.length === 1
                ? `${displayName(signIn[0]!)} is waiting for your sign-in.`
                : `${signIn.length} are waiting for your sign-in.`}
            </span>
          </span>
          <span className="library-home__actions">
            {signIn.map((entry) => (
              <Button
                key={entry.key}
                variant="secondary"
                size="small"
                aria-label={`Sign in to ${displayName(entry)}`}
                onClick={() => onDetails(entry)}
              >
                {connectionMark(entry, 16)}
                {displayName(entry)}
              </Button>
            ))}
          </span>
        </section>
      )}

      {(popular.length > 0 || recent.length > 0) && (
        <div className="library-home__lower" style={rise(3)}>
          {popular.length > 0 && (
            <section
              className="library-home__block library-home__block--wide"
              aria-label="Popular with your team"
            >
              <SectionHead
                eyebrow="Recommended"
                title="Popular with your team"
                headingRef={picksHead}
                hint="Skills your colleagues rely on that your agents don't have yet."
                action={
                  <AppLink
                    href="/library?view=skills"
                    className="library-home__link"
                    onClick={go('skills')}
                  >
                    View all {skillCount} skills →
                  </AppLink>
                }
              />
              <ul className="library-home__picks">
                {popular.map(({ entry, leaving }) => (
                  <li
                    key={entry.key}
                    data-pick-key={entry.key}
                    className={
                      leaving
                        ? 'library-home__pick library-home__pick--leaving'
                        : 'library-home__pick'
                    }
                    inert={leaving || undefined}
                  >
                    <article className="index-card index-card--activatable library-home__pick-card">
                      <div className="index-card__body">
                        <IndexCardLink
                          href={ctx.detailsHref(entry)}
                          onActivate={() => onDetails(entry)}
                          title={
                            <span className="library-home__pick-top">
                              <EntryMark entry={entry} size={40} />
                              <span className="library-home__pick-name">
                                <span>{displayName(entry)}</span>
                                <span className="library-home__pick-kind">{cardKind(entry)}</span>
                              </span>
                            </span>
                          }
                          description={
                            <span className="library-home__pick-text">{whatItDoes(entry)}</span>
                          }
                        />
                      </div>
                      <div className="index-card__actions library-home__pick-foot">
                        <span className="library-home__proof">
                          <UsersIcon aria-hidden size={14} />
                          {usedBy(entry)}
                        </span>
                        {isAdded(entry) ? (
                          <Button variant="invisible" block disabled>
                            <CheckIcon aria-hidden size={16} />
                            Added
                          </Button>
                        ) : (
                          <Button
                            variant="secondary"
                            block
                            aria-label={`Add ${displayName(entry)} to your agents`}
                            onClick={() => ctx.onToggleAgents(entry, true)}
                          >
                            <PlusIcon aria-hidden size={16} />
                            Add
                          </Button>
                        )}
                      </div>
                    </article>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {recent.length > 0 && (
            <section
              className="library-home__block library-home__block--side"
              aria-label="Recently added by your team"
            >
              <SectionHead eyebrow="From your team" title="Recently added" hint="Last 30 days." />
              <ul className="library-home__rows">
                {recent.map((entry) => (
                  <li key={entry.key}>
                    <ListRow
                      href={`/library?view=${tabOfSection(entry.section.key) ?? 'all'}&sel=${encodeURIComponent(entry.key)}`}
                      mark={<EntryMark entry={entry} size={32} />}
                      title={displayName(entry)}
                      sub={`${kindName(entry)} · ${entry.page.owner_label} · ${relativeAgo(entry.page.added_iso!)}`}
                      action={
                        <OverflowMenu
                          label={`Actions for ${displayName(entry)}`}
                          items={cardActions.menu(entry)}
                          variant="invisible"
                        />
                      }
                    />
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
