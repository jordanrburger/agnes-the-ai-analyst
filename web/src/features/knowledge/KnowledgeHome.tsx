import { Button, SearchInput } from '@keboola/design'
import { useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { KEYS, libraryApi } from '../library/api'
import { entriesOf, type Entry } from '../library/types'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  AppLink,
  KnowledgeMap,
  StateView,
  StatusMark,
  foldText,
  matchesAllTerms,
  useNarrow,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
} from '../../patterns'
import { askAgnes } from '../../patterns/askHandoff'
import { knowledgeStatus } from './KnowledgeStatus'
import { knowledgePath } from './tabs'
import { familyLine, topicHref, type Disagreement, type Topic } from './topics'
import { topicMark } from './topicParts'
import { useTopics } from './useTopics'
import './KnowledgeHome.css'

const FEATURED = 8
const FEATURED_NARROW = 4

const SOURCE_SECTIONS = new Set(['data_package', 'recipe', 'files'])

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

function countLine(t: Topic): string {
  const parts: string[] = []
  if (t.definitions.length)
    parts.push(t.definitions.length === 1 ? '1 definition' : `${t.definitions.length} definitions`)
  if (t.decisions.length)
    parts.push(t.decisions.length === 1 ? '1 decision' : `${t.decisions.length} decisions`)
  if (t.memory.length) parts.push(`${t.memory.length} learned`)
  if (t.answers.length)
    parts.push(t.answers.length === 1 ? '1 ready answer' : `${t.answers.length} ready answers`)
  return parts.join(' · ')
}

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

function whoActs(d: Disagreement): string {
  if (d.canSettle) return 'You can settle this.'
  return d.why === 'settled'
    ? 'Agents follow the decision. A curator retires the other item.'
    : 'Agents can’t tell which is right. A curator picks one.'
}

function useMapData(topics: readonly Topic[], usedFor: ReturnType<typeof useTopics>['usedFor']) {
  return useMemo(() => {
    const nodes: KnowledgeMapNode[] = []
    const links: KnowledgeMapLink[] = []
    const packages = new Map<string, string>()
    const linked = new Set<string>()
    for (const t of topics) {
      for (const def of t.definitions)
        for (const p of usedFor(def)) {
          packages.set(p.slug, p.name)
          linked.add(t.id)
          links.push({ source: `topic:${t.id}`, target: `pkg:${p.slug}`, label: 'uses' })
        }
    }
    const shownTopics = topics.filter((t) => linked.has(t.id) || t.state === 'conflict')
    for (const t of shownTopics)
      nodes.push({ id: `topic:${t.id}`, label: t.name, group: 'topic', weight: 2 + t.size })
    for (const [slug, name] of packages)
      nodes.push({ id: `pkg:${slug}`, label: name, group: 'data', weight: 2 })
    const groups: KnowledgeMapGroup[] = [
      { key: 'topic', label: 'Topics', one: 'Topic', count: shownTopics.length },
      { key: 'data', label: 'Data packages', one: 'Data package', count: packages.size },
    ]
    return { nodes, links, groups }
  }, [topics, usedFor])
}

export function KnowledgeHome({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user'> & { instance?: { brand?: string } }
}) {
  const navigate = useNavigate()
  const { topics, pending, failed, usedFor } = useTopics(api, bootstrap, true)
  const [q, setQ] = useState('')
  const narrow = useNarrow()
  const terms0 = q.trim()
  const library = useQuery({
    queryKey: KEYS.page(),
    queryFn: () => libraryApi(api).page(),
    enabled: terms0 !== '',
    staleTime: 5 * 60_000,
  })
  const sources = useMemo<Entry[]>(() => {
    if (!terms0 || !library.data) return []
    return library.data.sections
      .filter((section) => SOURCE_SECTIONS.has(section.key))
      .flatMap(entriesOf)
      .filter((entry) =>
        matchesAllTerms([entry.name, entry.description].map(foldText).join(' '), terms0),
      )
      .slice(0, 6)
  }, [library.data, terms0])
  const map = useMapData(topics, usedFor)
  const showMap = !narrow && map.links.length > 0
  const unsettled = useMemo(
    () =>
      topics.flatMap((t) =>
        t.disagreements.filter((d) => d.why === 'conflict').map((d) => ({ topic: t, d })),
      ),
    [topics],
  )
  const terms = q.trim()
  const shown = useMemo(() => {
    if (!terms) return topics
    const needle = foldText(terms)
    const rank = (t: Topic) => {
      const name = foldText(t.name)
      if (name === needle || name.startsWith(needle)) return 0
      if (name.includes(needle)) return 1
      if (t.aliases.some((a) => foldText(a).includes(needle))) return 2
      return 3
    }
    return topics
      .filter((t) => matchesAllTerms(searchText(t), terms))
      .sort((a, b) => rank(a) - rank(b))
  }, [topics, terms])
  const featured = terms
    ? shown
    : shown.filter((t) => t.state !== 'conflict').slice(0, narrow ? FEATURED_NARROW : FEATURED)

  if (failed)
    return (
      <StateView state="failed" message="Knowledge couldn’t load. Reload the page to try again." />
    )

  return (
    <div className="knowledge-home">
      <form
        className="knowledge-home__find"
        role="search"
        onSubmit={(e) => {
          e.preventDefault()
          if (terms) askAgnes(terms)
        }}
      >
        <SearchInput
          aria-label="Search topics or ask Agnes"
          placeholder="Search topics or ask Agnes"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        {terms ? (
          <Button type="submit" variant="secondary">
            Ask Agnes
          </Button>
        ) : null}
      </form>

      {!terms && (showMap || unsettled.length > 0 || pending) ? (
        <div
          className={`knowledge-home__hero${showMap && (unsettled.length > 0 || pending) ? '' : ' knowledge-home__hero--one'}`}
        >
          {showMap ? (
            <div className="knowledge-home__map">
              <KnowledgeMap
                title="What Agnes knows"
                meta={`The ${map.groups[0]?.count ?? 0} topics that use data, and anything unsettled. Pick one to open it.`}
                label="Map of topics and the data packages they use"
                loading={pending}
                nodes={map.nodes}
                links={map.links}
                groups={map.groups}
                onSelect={(id) => {
                  if (!id) return
                  if (id.startsWith('topic:')) void navigate({ href: topicHref(id.slice(6)) })
                  else if (id.startsWith('pkg:'))
                    void navigate({ href: `/catalog/p/${encodeURIComponent(id.slice(4))}` })
                }}
                height={320}
                legend
              />
            </div>
          ) : null}
          {pending || unsettled.length > 0 ? (
            <section className="knowledge-home__unsettled" aria-labelledby="kh-unsettled">
              <div className="knowledge-home__head">
                <h2 id="kh-unsettled">Unsettled</h2>
                <span>Agents may answer these inconsistently</span>
              </div>
              {pending ? (
                <StateView state="loading" message="Checking for disagreements" />
              ) : (
                <ul className="knowledge-home__cards">
                  {unsettled.map(({ topic, d }) => (
                    <li key={d.key}>
                      <AppLink href={topicHref(topic.id)} className="knowledge-home__conflict">
                        <span className="knowledge-home__conflict-title">{topic.name}</span>
                        <span className="knowledge-home__versus">
                          <span>{d.a.title}</span>
                          <span className="knowledge-home__vs" aria-label="versus">
                            vs
                          </span>
                          <span>{d.b.title}</span>
                        </span>
                        <span className="knowledge-home__who">{whoActs(d)}</span>
                      </AppLink>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          ) : null}
        </div>
      ) : null}

      <section aria-labelledby="kh-topics">
        <div className="knowledge-home__head">
          <h2 id="kh-topics">{terms ? `Topics matching “${terms}”` : 'Topics'}</h2>
          <span>
            {terms
              ? pending
                ? 'Searching…'
                : `${shown.length} found`
              : 'Everything Agnes knows about one concept, in one place'}
          </span>
          {terms || pending ? null : (
            <AppLink href={knowledgePath('topics')} className="knowledge-home__more">
              See all {topics.length} topics
            </AppLink>
          )}
        </div>
        {pending ? (
          <StateView state="loading" message="Gathering topics" />
        ) : featured.length === 0 ? (
          <p className="knowledge-home__calm">
            {terms
              ? 'No topic matches. Press Enter to ask Agnes instead.'
              : 'Topics appear as you agree on definitions and decisions.'}
          </p>
        ) : (
          <ul className="knowledge-home__topics">
            {featured.map((t) => {
              const mark = topicMark(t)
              return (
                <li key={t.id}>
                  <AppLink href={topicHref(t.id)} className="knowledge-home__topic">
                    <span className="knowledge-home__topic-row">
                      <span className="knowledge-home__topic-name">{t.name}</span>
                      {mark ? (
                        <span className="knowledge-home__topic-mark">
                          <StatusMark {...knowledgeStatus(mark)} />
                        </span>
                      ) : null}
                    </span>
                    <span className="knowledge-home__topic-lead">{lead(t)}</span>
                    <span className="knowledge-home__topic-foot">
                      {t.area ? <span className="knowledge-home__chip">{t.area}</span> : null}
                      <span>{countLine(t)}</span>
                    </span>
                  </AppLink>
                </li>
              )
            })}
          </ul>
        )}
        {terms && sources.length > 0 ? (
          <div className="knowledge-home__found">
            <div className="knowledge-home__head">
              <h2>In data and documents</h2>
              <span>{sources.length === 1 ? '1 match' : `${sources.length} matches`}</span>
            </div>
            <ul className="topic-rows">
              {sources.map((entry) => (
                <li key={entry.key} className="topic-row">
                  <AppLink
                    href={`/library?sel=${encodeURIComponent(entry.key)}`}
                    className="topic-row__main"
                  >
                    <span className="topic-row__title">{entry.name}</span>
                    <span className="topic-row__detail">
                      {[entry.section.label, entry.description].filter(Boolean).join(' · ')}
                    </span>
                  </AppLink>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {terms ? (
          <p className="knowledge-home__elsewhere">
            Also look in{' '}
            <AppLink href={`/library?q=${encodeURIComponent(terms)}`}>data and documents</AppLink>{' '}
            or{' '}
            <AppLink href={`/knowledge/all?q=${encodeURIComponent(terms)}`}>
              every definition, decision and memory item
            </AppLink>
            .
          </p>
        ) : null}
      </section>

      {!terms ? (
        <section aria-labelledby="kh-sources">
          <div className="knowledge-home__head">
            <h2 id="kh-sources">Sources</h2>
            <span>What Agnes reads</span>
          </div>
          <ul className="knowledge-home__sources">
            <li>
              <AppLink href="/library?view=data" className="knowledge-home__source">
                <span className="knowledge-home__source-name">Data</span>
                <span>Governed tables and recipes Agnes can query</span>
              </AppLink>
            </li>
            <li>
              <AppLink href="/library?view=files" className="knowledge-home__source">
                <span className="knowledge-home__source-name">Documents</span>
                <span>Folders and files Agnes reads</span>
              </AppLink>
            </li>
            <li>
              <AppLink href="/library?map=open" className="knowledge-home__source">
                <span className="knowledge-home__source-name">People and projects</span>
                <span>Clients, people and projects found in your documents</span>
              </AppLink>
            </li>
            <li>
              <AppLink href="/knowledge/all" className="knowledge-home__source">
                <span className="knowledge-home__source-name">Everything</span>
                <span>Every definition, decision and memory item</span>
              </AppLink>
            </li>
          </ul>
        </section>
      ) : null}
    </div>
  )
}
