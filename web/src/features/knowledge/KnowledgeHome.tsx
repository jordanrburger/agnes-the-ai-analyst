import { useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { KEYS, libraryApi } from '../library/api'
import { entriesOf, type Entry } from '../library/types'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  AppLink,
  KnowledgeMap,
  ListRow,
  StateView,
  StatusMark,
  foldText,
  matchesAllTerms,
  momentText,
  useNarrow,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
} from '../../patterns'
import { AskBar } from '../../patterns/AskBar'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { KindTile } from '../../patterns/KindTile'
import { LandingBoard, LandingCard, LandingPage, LandingSection } from '../../patterns/LandingPage'
import { askAgnes } from '../../patterns/askHandoff'
import { KnowledgeHelp } from './KnowledgeHelp'
import { knowledgeStatus } from './KnowledgeStatus'
import { knowledgePath } from './tabs'
import {
  NO_OWNER_FLAG,
  familyLine,
  topicFlags,
  topicHref,
  type Disagreement,
  type Topic,
} from './topics'
import { topicMark } from './topicParts'
import { useTopics } from './useTopics'
import './KnowledgeHome.css'

const KEY_TOPICS = 6
const SOURCE_SECTIONS = new Set(['data_package', 'recipe', 'files'])
const DATA_SECTIONS = new Set(['data_package'])
const MAP_KEY = 'knowledge-home-map'

type ColorBy = 'kind' | 'area' | 'status'
interface MapPrefs {
  colorBy: ColorBy
  shown: string[]
}
const MAP_DEFAULT: MapPrefs = { colorBy: 'kind', shown: ['data'] }

function readPrefs(): MapPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(MAP_KEY) ?? 'null') as Partial<MapPrefs> | null
    if (!raw) return MAP_DEFAULT
    const colorBy = ['kind', 'area', 'status'].includes(raw.colorBy ?? '')
      ? (raw.colorBy as ColorBy)
      : MAP_DEFAULT.colorBy
    return { colorBy, shown: Array.isArray(raw.shown) ? raw.shown : MAP_DEFAULT.shown }
  } catch {
    return MAP_DEFAULT
  }
}

function writePrefs(prefs: MapPrefs) {
  try {
    localStorage.setItem(MAP_KEY, JSON.stringify(prefs))
  } catch {
    return
  }
}

const searchText = (t: Topic) =>
  [
    t.name,
    ...t.aliases,
    t.area ?? '',
    ...t.definitions.flatMap((d) => [d.summary, d.glossary?.text ?? '']),
    ...t.decisions.flatMap((d) => [d.title, d.summary]),
    ...t.memory.flatMap((m) => [m.title, m.statement]),
    ...t.answers.map((a) => a.name),
  ]
    .map(foldText)
    .join(' ')

function lead(t: Topic): string {
  return leadText(t).replace(/\.\s*$/, '')
}

function leadText(t: Topic): string {
  if (t.family) return familyLine(t)
  if (t.agentsUse) return t.agentsUse.text
  const def = t.definitions[0]
  if (def) return def.glossary?.text || def.summary
  return t.decisions[0]?.summary ?? t.memory[0]?.statement ?? ''
}

const STATUS_GROUPS: { key: Topic['state']; label: string }[] = [
  { key: 'agreed', label: 'Agreed' },
  { key: 'waiting', label: 'Waiting' },
  { key: 'not_reviewed', label: 'Not reviewed' },
  { key: 'conflict', label: 'Conflict' },
]

function useMapData(
  topics: readonly Topic[],
  usedFor: ReturnType<typeof useTopics>['usedFor'],
  prefs: MapPrefs,
) {
  return useMemo(() => {
    const showData = prefs.shown.includes('data')
    const showLoose = prefs.shown.includes('loose')
    const links: KnowledgeMapLink[] = []
    const packages = new Map<string, string>()
    const linked = new Set<string>()
    for (const t of topics)
      for (const def of t.definitions)
        for (const p of usedFor(def)) {
          packages.set(p.slug, p.name)
          linked.add(t.id)
          if (showData)
            links.push({ source: `topic:${t.id}`, target: `pkg:${p.slug}`, label: 'uses' })
        }
    for (const t of topics)
      for (const r of t.related)
        if (t.id < r)
          links.push({ source: `topic:${t.id}`, target: `topic:${r}`, label: 'related' })
    const shownTopics = topics.filter(
      (t) => showLoose || linked.has(t.id) || t.state === 'conflict',
    )
    const ids = new Set(shownTopics.map((t) => `topic:${t.id}`))
    const groupOf = (t: Topic) =>
      prefs.colorBy === 'area'
        ? `area:${t.area ?? '—'}`
        : prefs.colorBy === 'status'
          ? `status:${t.state}`
          : 'topic'
    const nodes: KnowledgeMapNode[] = shownTopics.map((t) => ({
      id: `topic:${t.id}`,
      label: t.name,
      group: groupOf(t),
      weight: 2 + t.size,
    }))
    if (showData)
      for (const [slug, name] of packages)
        nodes.push({ id: `pkg:${slug}`, label: name, group: 'data', weight: 2 })
    const count = (key: string) => nodes.filter((n) => n.group === key).length
    const topicGroups: KnowledgeMapGroup[] =
      prefs.colorBy === 'area'
        ? [...new Set(shownTopics.map((t) => t.area ?? '—'))]
            .sort((a, b) => Number(a === '—') - Number(b === '—') || a.localeCompare(b))
            .map((a) => ({
              key: `area:${a}`,
              label: a === '—' ? 'No area' : a,
              count: count(`area:${a}`),
            }))
        : prefs.colorBy === 'status'
          ? STATUS_GROUPS.map((s) => ({
              key: `status:${s.key}`,
              label: s.label,
              count: count(`status:${s.key}`),
            }))
          : [{ key: 'topic', label: 'Topics', one: 'Topic', count: shownTopics.length }]
    const dataGroups: KnowledgeMapGroup[] = showData
      ? [{ key: 'data', label: 'Data packages', one: 'Data package', count: packages.size }]
      : []
    const groups =
      prefs.colorBy === 'kind' ? [...topicGroups, ...dataGroups] : [...dataGroups, ...topicGroups]
    return {
      nodes,
      links: links.filter(
        (l) => ids.has(l.source) && (l.target.startsWith('pkg:') || ids.has(l.target)),
      ),
      groups,
      shown: shownTopics.length,
    }
  }, [topics, usedFor, prefs])
}

export function KnowledgeHome({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user'> & { instance?: { brand?: string } }
}) {
  const navigate = useNavigate()
  const { topics, pending, failed, usedFor, role } = useTopics(api, bootstrap, true)
  const [q, setQ] = useState('')
  const [prefs, setPrefs] = useState<MapPrefs>(readPrefs)
  const narrow = useNarrow()
  const terms = q.trim()
  const library = useQuery({
    queryKey: KEYS.page(),
    queryFn: () => libraryApi(api).page(),
    staleTime: 5 * 60_000,
  })
  const libraryEntries = useMemo<Entry[]>(
    () =>
      (library.data?.sections ?? [])
        .filter((section) => SOURCE_SECTIONS.has(section.key))
        .flatMap(entriesOf)
        .filter((entry) => !entry.parentKey),
    [library.data],
  )
  const dataCount = libraryEntries.filter((e) => DATA_SECTIONS.has(e.section.key)).length
  const docCount = libraryEntries.filter((e) => e.section.key === 'files').length
  const sources = useMemo<Entry[]>(() => {
    if (!terms) return []
    return libraryEntries
      .filter((entry) =>
        matchesAllTerms([entry.name, entry.description].map(foldText).join(' '), terms),
      )
      .slice(0, 6)
  }, [libraryEntries, terms])
  const map = useMapData(topics, usedFor, prefs)
  const curator = bootstrap.user.is_admin === true || (role !== null && role !== 'member')
  const issues = useMemo(
    () => topics.flatMap((t) => t.disagreements.map((d) => ({ topic: t, d }))),
    [topics],
  )
  const waiting = useMemo(
    () => topics.filter((t) => t.needsYou && !t.disagreements.some((d) => d.canSettle)),
    [topics],
  )
  const ranked = useMemo((): { t: Topic; r: number }[] => {
    if (!terms) return topics.map((t) => ({ t, r: 9 }))
    const needle = foldText(terms)
    const rank = (t: Topic) => {
      const name = foldText(t.name)
      if (name === needle || name.startsWith(needle)) return 0
      if (t.aliases.some((a) => foldText(a).startsWith(needle))) return 1
      if (name.includes(needle)) return 2
      if (t.aliases.some((a) => foldText(a).includes(needle))) return 3
      return 4
    }
    return topics
      .filter((t) => matchesAllTerms(searchText(t), terms))
      .map((t) => ({ t, r: rank(t) }))
      .sort((a, b) => a.r - b.r)
  }, [topics, terms])
  const best = terms ? ranked[0] : undefined
  const pinned = best && best.r <= 1 ? best.t : undefined
  const found = ranked.map(({ t }) => t).filter((t) => t !== pinned)
  const keyTopics = useMemo(
    () =>
      [...topics]
        .filter((t) => t.state !== 'conflict')
        .sort(
          (a, b) =>
            Number(b.state === 'agreed') - Number(a.state === 'agreed') ||
            b.size - a.size ||
            a.name.localeCompare(b.name),
        )
        .slice(0, KEY_TOPICS),
    [topics],
  )
  const areas = useMemo(() => {
    const by = new Map<string, Topic[]>()
    for (const t of topics) if (t.area) by.set(t.area, [...(by.get(t.area) ?? []), t])
    return [...by.entries()]
      .map(([name, list]) => ({
        name,
        total: list.length,
        agreed: list.filter((t) => t.state === 'agreed').length,
      }))
      .sort((a, b) => b.total - a.total || a.name.localeCompare(b.name))
  }, [topics])
  const weakest = useMemo(
    () =>
      [...areas]
        .filter((a) => a.total >= 3)
        .sort((a, b) => a.agreed / a.total - b.agreed / b.total || b.total - a.total)
        .slice(0, 2),
    [areas],
  )

  if (failed)
    return (
      <StateView state="failed" message="Knowledge couldn’t load. Reload the page to try again." />
    )

  const needsMe = issues.filter(({ d }) => d.canSettle).length + waiting.length
  const actionable = needsMe > 0
  const leadLine =
    needsMe > 0 ? (
      <a href="#knowledge-attention" className="knowledge-lead__link">
        {needsMe === 1 ? '1 thing needs you' : `${needsMe} things need you`}
      </a>
    ) : (
      'What your company agreed, what Agnes learned, and the data it reads.'
    )
  const changePrefs = (updated: MapPrefs) => {
    setPrefs(updated)
    writePrefs(updated)
  }

  return (
    <LandingPage
      title="Knowledge"
      aside={<KnowledgeHelp labelled={!narrow} />}
      lead={<span className="knowledge-lead">{leadLine}</span>}
      hero={
        <AskBar
          label="Search Knowledge or ask Agnes"
          placeholder="Search topics, definitions and data, or ask a question"
          value={q}
          onChange={setQ}
          onSend={(text) => {
            if (text.trim()) askAgnes(text.trim())
          }}
        />
      }
    >
      {terms ? (
        <SearchResults
          terms={terms}
          pending={pending}
          pinned={pinned}
          found={found}
          sources={sources}
        />
      ) : (
        <>
          {curator || actionable ? (
            <div id="knowledge-attention" className="knowledge-attention">
              {curator ? (
                <LandingBoard
                  main={<Attention issues={issues} waiting={waiting} />}
                  side={<Coverage topics={topics} pending={pending} weakest={weakest} />}
                />
              ) : (
                <Attention issues={issues} waiting={waiting} />
              )}
            </div>
          ) : null}

          <LandingSection title="What’s in Knowledge">
            <ul className="knowledge-kinds">
              <KindLink
                href={knowledgePath('topics')}
                kind="library"
                name="Topics"
                count={pending ? undefined : topics.length}
                line="One page per business idea, like ARR or Churn: what it means, what was decided and the data behind it."
              />
              <KindLink
                href="/library?view=data"
                kind="data"
                name="Data"
                count={library.data ? dataCount : undefined}
                line="Tables and data packages Agnes can query."
              />
              <KindLink
                href="/library?view=files"
                kind="folder"
                name="Documents"
                count={library.data ? docCount : undefined}
                line="Folders and files Agnes reads."
              />
              <KindLink
                href="/library?map=open"
                kind="group"
                name="People and projects"
                line="Clients, people and projects found in your documents."
              />
            </ul>
          </LandingSection>

          {!curator && !actionable && issues.length > 0 ? <SortingOut issues={issues} /> : null}

          {map.nodes.length > 0 || pending ? (
            <LandingSection
              title="Map"
              aside={
                <DisplayMenu
                  compact={narrow}
                  grouping={{
                    label: 'Colour by',
                    items: [
                      { value: 'kind', label: 'Type' },
                      { value: 'area', label: 'Area' },
                      { value: 'status', label: 'Status' },
                    ],
                    value: prefs.colorBy,
                    onChange: (next) => changePrefs({ ...prefs, colorBy: next as ColorBy }),
                  }}
                  fields={{
                    label: 'Show',
                    items: [
                      { key: 'data', label: 'Data packages' },
                      { key: 'loose', label: 'Topics that use no data' },
                    ],
                    shown: prefs.shown,
                    onChange: (shown) => changePrefs({ ...prefs, shown }),
                  }}
                  changed={
                    prefs.colorBy !== MAP_DEFAULT.colorBy ||
                    prefs.shown.join() !== MAP_DEFAULT.shown.join()
                  }
                  onReset={() => changePrefs(MAP_DEFAULT)}
                />
              }
            >
              <KnowledgeMap
                label="Map of topics and the data they use"
                meta={
                  pending
                    ? undefined
                    : map.shown < topics.length && !prefs.shown.includes('loose')
                      ? `${map.shown} of ${topics.length} topics. ${topics.length - map.shown} that use no data are hidden; show them in Display.`
                      : `${map.shown} topics. Pick one to open it.`
                }
                loading={pending}
                nodes={map.nodes}
                links={map.links}
                groups={map.groups}
                onSelect={(id) => {
                  if (!id) return
                  if (id.startsWith('topic:')) void navigate({ href: topicHref(id.slice(6)) })
                  else if (id.startsWith('pkg:')) {
                    const name = map.nodes.find((n) => n.id === id)?.label ?? ''
                    void navigate({ href: `/library?view=data&q=${encodeURIComponent(name)}` })
                  }
                }}
                height={narrow ? 260 : 380}
                legend
              />
            </LandingSection>
          ) : null}

          {areas.length > 0 ? (
            <LandingSection
              title="Browse by area"
              aside={
                <AppLink href={knowledgePath('topics')} className="landing-card__link">
                  All topics
                </AppLink>
              }
            >
              <ul className="knowledge-areas">
                {areas.map((a) => (
                  <li key={a.name}>
                    <AppLink
                      href={`${knowledgePath('topics')}?area=${encodeURIComponent(a.name)}`}
                      className="knowledge-area"
                    >
                      <span className="knowledge-area__name">{a.name}</span>
                      <span
                        className="knowledge-area__bar"
                        role="img"
                        aria-label={`${a.agreed} of ${a.total} agreed`}
                      >
                        <span style={{ width: `${(a.agreed / a.total) * 100}%` }} />
                      </span>
                      <span className="knowledge-area__agreed">
                        {a.total === 1 ? '1 topic' : `${a.total} topics`} ·{' '}
                        {Math.round((a.agreed / a.total) * 100)}% agreed
                      </span>
                    </AppLink>
                  </li>
                ))}
              </ul>
            </LandingSection>
          ) : null}

          <LandingSection
            title="Key topics"
            aside={
              <AppLink href={knowledgePath('topics')} className="landing-card__link">
                See all {topics.length} topics
              </AppLink>
            }
          >
            {pending ? (
              <StateView state="loading" message="Gathering topics" />
            ) : keyTopics.length === 0 ? (
              <p className="knowledge-home__calm">
                Topics appear as you agree on definitions and decisions.
              </p>
            ) : (
              <ul className="knowledge-topics">
                {keyTopics.map((t) => (
                  <li key={t.id}>
                    <TopicCard topic={t} />
                  </li>
                ))}
              </ul>
            )}
          </LandingSection>
        </>
      )}
    </LandingPage>
  )
}

function KindLink({
  href,
  kind,
  name,
  count,
  line,
}: {
  href: string
  kind: 'library' | 'data' | 'folder' | 'group'
  name: string
  count?: number
  line: string
}) {
  return (
    <li>
      <AppLink href={href} className="knowledge-kind">
        <KindTile kind={kind} size={40} />
        <span className="knowledge-kind__head">
          <span className="knowledge-kind__name">{name}</span>
          {count !== undefined ? <span className="knowledge-kind__count">{count}</span> : null}
        </span>
        <span className="knowledge-kind__line">{line}</span>
      </AppLink>
    </li>
  )
}

function issueRow({ topic, d }: { topic: Topic; d: Disagreement }) {
  return (
    <ListRow
      key={d.key}
      size="large"
      href={topicHref(topic.id)}
      mark={
        <span className="knowledge-issue__mark" data-why={d.why} aria-hidden="true">
          {d.why === 'conflict' ? '≠' : '↺'}
        </span>
      }
      title={
        d.why === 'conflict'
          ? `${topic.name}: two meanings in use`
          : `${topic.name}: a learned rule is out of date`
      }
      sub={
        d.why === 'conflict'
          ? `“${d.a.title}” or “${d.b.title}”`
          : `“${d.b.title}” was replaced by “${d.a.title}”`
      }
      clamp={1}
      trailing={
        <span className="knowledge-issue__who" data-you={d.canSettle ? '' : undefined}>
          {d.canSettle ? 'Settle' : 'Waiting on a curator'}
        </span>
      }
    />
  )
}

function Attention({
  issues,
  waiting,
}: {
  issues: { topic: Topic; d: Disagreement }[]
  waiting: Topic[]
}) {
  const ordered = [
    ...issues.filter(({ d }) => d.why === 'conflict'),
    ...issues.filter(({ d }) => d.why === 'settled'),
  ]
  const count = ordered.length + waiting.length
  return (
    <LandingCard
      title="Needs attention"
      count={count || undefined}
      empty={count === 0 ? 'Nothing disagrees. Agents get one answer for every topic.' : undefined}
    >
      <div className="knowledge-issues">
        {waiting.map((t) => (
          <ListRow
            key={`wait:${t.id}`}
            size="large"
            href={topicHref(t.id)}
            mark={
              <span className="knowledge-issue__mark" data-why="you" aria-hidden="true">
                ✓
              </span>
            }
            title={`${t.name}: waiting for you`}
            sub={[...t.decisions, ...t.memory]
              .filter((x) => x.needsAction)
              .map((x) => `“${x.title}”`)
              .join(', ')}
            clamp={1}
            trailing={
              <span className="knowledge-issue__who" data-you="">
                Review
              </span>
            }
          />
        ))}
        {ordered.map(issueRow)}
      </div>
    </LandingCard>
  )
}

function SortingOut({ issues }: { issues: { topic: Topic; d: Disagreement }[] }) {
  return (
    <p className="knowledge-sorting">
      <span className="knowledge-sorting__dot" aria-hidden="true" />
      {issues.length === 1 ? '1 topic is' : `${issues.length} topics are`} being sorted out by
      curators:{' '}
      {issues.map(({ topic, d }, i) => (
        <span key={d.key}>
          {i > 0 ? ', ' : ''}
          <AppLink href={topicHref(topic.id)}>{topic.name}</AppLink>
        </span>
      ))}
      . Agents follow the agreed meaning meanwhile.
    </p>
  )
}

function Coverage({
  topics,
  pending,
  weakest,
}: {
  topics: readonly Topic[]
  pending: boolean
  weakest: { name: string; total: number; agreed: number }[]
}) {
  const total = topics.length
  const by = (state: Topic['state']) => topics.filter((t) => t.state === state).length
  const parts = [
    { key: 'agreed', label: 'Agreed', n: by('agreed') },
    { key: 'waiting', label: 'Waiting', n: by('waiting') },
    { key: 'not_reviewed', label: 'Not reviewed', n: by('not_reviewed') },
    { key: 'conflict', label: 'Conflict', n: by('conflict') },
  ]
  const agreed = parts[0]!.n
  const ownerless = topics.filter((t) => topicFlags(t).includes(NO_OWNER_FLAG)).length
  const topicsHref = knowledgePath('topics')
  return (
    <LandingCard title="Coverage" loading={pending}>
      <div className="knowledge-coverage">
        <p className="knowledge-coverage__big">
          <strong>{agreed}</strong> of {total} topics agreed
        </p>
        <span
          className="knowledge-coverage__bar"
          role="img"
          aria-label={`${agreed} of ${total} agreed`}
        >
          {parts.map((p) =>
            p.n > 0 ? <span key={p.key} data-part={p.key} style={{ flexGrow: p.n }} /> : null,
          )}
        </span>
        <ul className="knowledge-coverage__list">
          {parts.map((p) => (
            <li key={p.key}>
              <AppLink href={`${topicsHref}?status=${encodeURIComponent(p.label)}`}>
                <span className="knowledge-coverage__dot" data-part={p.key} aria-hidden="true" />
                <span>{p.label}</span>
                <span className="knowledge-coverage__n">{p.n}</span>
              </AppLink>
            </li>
          ))}
          <li>
            <AppLink href={`${topicsHref}?flag=${encodeURIComponent(NO_OWNER_FLAG)}`}>
              <span className="knowledge-coverage__dot" data-part="owner" aria-hidden="true" />
              <span>Without an owner</span>
              <span className="knowledge-coverage__n">{ownerless}</span>
            </AppLink>
          </li>
        </ul>
        {weakest.length > 0 ? (
          <p className="knowledge-coverage__weak">
            Least agreed:{' '}
            {weakest.map((a, i) => (
              <span key={a.name}>
                {i > 0 ? ', ' : ''}
                <AppLink href={`${topicsHref}?area=${encodeURIComponent(a.name)}`}>
                  {a.name}
                </AppLink>{' '}
                {a.agreed} of {a.total}
              </span>
            ))}
          </p>
        ) : null}
      </div>
    </LandingCard>
  )
}

function TopicCard({ topic: t }: { topic: Topic }) {
  const mark = topicMark(t)
  return (
    <AppLink href={topicHref(t.id)} className="knowledge-topic">
      <span className="knowledge-topic__head">
        <span className="knowledge-topic__name">{t.name}</span>
        {mark ? <StatusMark {...knowledgeStatus(mark)} /> : null}
      </span>
      <span className="knowledge-topic__lead">{lead(t)}</span>
      {t.area ? <span className="knowledge-topic__area">{t.area}</span> : null}
    </AppLink>
  )
}

function SearchResults({
  terms,
  pending,
  pinned,
  found,
  sources,
}: {
  terms: string
  pending: boolean
  pinned: Topic | undefined
  found: Topic[]
  sources: Entry[]
}) {
  const use = pinned?.agentsUse
  const pinnedMark = pinned ? topicMark(pinned) : null
  let pinnedFrom: ReactNode = null
  if (pinned)
    pinnedFrom = pinned.family
      ? 'Related measures'
      : use
        ? use.agreed
          ? 'What agents use'
          : 'What agents use · Not agreed yet'
        : 'Nothing is agreed yet'
  return (
    <>
      {pinned ? (
        <AppLink
          href={topicHref(pinned.id)}
          className="knowledge-home__pinned"
          data-agreed={use?.agreed ? '' : undefined}
        >
          <span className="knowledge-topic__head">
            <span className="knowledge-topic__name">{pinned.name}</span>
            {pinnedMark ? <StatusMark {...knowledgeStatus(pinnedMark)} /> : null}
          </span>
          <span className="knowledge-home__pinned-text">{lead(pinned)}</span>
          <span className="knowledge-home__pinned-from">{pinnedFrom} · Open the topic →</span>
        </AppLink>
      ) : null}
      <LandingSection title={pinned ? 'More topics' : 'Topics'}>
        {pending ? (
          <StateView state="loading" message="Searching" />
        ) : found.length === 0 ? (
          <p className="knowledge-home__calm">
            {pinned
              ? 'No other topic matches.'
              : 'No topic matches. Press Enter to ask Agnes instead.'}
          </p>
        ) : (
          <ul className="knowledge-topics">
            {found.slice(0, 9).map((t) => (
              <li key={t.id}>
                <TopicCard topic={t} />
              </li>
            ))}
          </ul>
        )}
      </LandingSection>
      {sources.length > 0 ? (
        <LandingSection title="Data and documents">
          <LandingCard title={sources.length === 1 ? '1 match' : `${sources.length} matches`}>
            <div className="knowledge-issues">
              {sources.map((entry) => (
                <ListRow
                  key={entry.key}
                  href={`/library?sel=${encodeURIComponent(entry.key)}`}
                  mark={
                    <KindTile
                      kind={DATA_SECTIONS.has(entry.section.key) ? 'data' : 'folder'}
                      size={28}
                    />
                  }
                  title={entry.name}
                  sub={[entry.section.label, entry.description].filter(Boolean).join(' · ')}
                  clamp={1}
                  meta={
                    entry.page.added_iso ? `Added ${momentText(entry.page.added_iso)}` : undefined
                  }
                />
              ))}
            </div>
          </LandingCard>
        </LandingSection>
      ) : null}
      <p className="knowledge-home__elsewhere">
        Also look in{' '}
        <AppLink href={`/knowledge/all?q=${encodeURIComponent(terms)}`}>Everything</AppLink>, or
        press Enter to ask Agnes.
      </p>
    </>
  )
}
