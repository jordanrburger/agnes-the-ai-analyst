import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { AppLink, FactList, type Fact } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { SectionCard } from '../../patterns/SectionCard'
import { usePaneSectionTag } from '../../patterns/PaneHost'
import { brainHomeOn } from './brainHomeSwitch'
import { brainPageFor, useBrainPages } from './brainHomePages'
import { layerOf, type KnowledgeMemoryRow } from './memoryGroups'
import type { Topic } from './topics'

const facts = (count: number) => pluralize(count, 'fact')
const fact = (label: string, text: string | null): Fact | null =>
  text ? { label, value: text } : null

function pickedUp(rows: readonly KnowledgeMemoryRow[]): string | null {
  if (rows.length === 0) return null
  const taught = rows.filter((r) => r.item.evidence_count > 0)
  const conversations = taught.reduce((sum, r) => sum + r.item.evidence_count, 0)
  const added = rows.length - taught.length
  return [
    taught.length > 0
      ? `${facts(taught.length)} taught in ${pluralize(conversations, 'conversation')}`
      : null,
    added > 0 ? `${facts(added)} added by a reviewer` : null,
  ]
    .filter(Boolean)
    .join(', ')
}

function approvedBy(rows: readonly KnowledgeMemoryRow[], topics: readonly Topic[]): string | null {
  const approvers = [
    ...new Set(
      topics
        .flatMap((t) => [...t.definitions, ...t.answers])
        .map((d) => d.approver)
        .filter((a): a is string => Boolean(a)),
    ),
  ]
  const verified = rows.filter((r) => r.item.verification === 'verified').length
  const parts = [
    approvers.length > 0 ? `${approvers.join(', ')} (metrics, terms and queries)` : null,
    verified > 0 ? `${facts(verified)} verified by checks` : null,
  ].filter(Boolean)
  return parts.length > 0 ? parts.join('; ') : null
}

function whoGetsIt(rows: readonly KnowledgeMemoryRow[]): string | null {
  const counts = new Map<string, number>()
  for (const r of rows) {
    const who = layerOf(r.item)
    counts.set(who, (counts.get(who) ?? 0) + 1)
  }
  if (counts.size === 0) return null
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([who, n]) => `${who} (${facts(n)})`)
    .join(', ')
}

export function BrainHomeSources({
  api,
  bootstrap,
  name,
  topics,
  memory,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'nav'>
  name: string
  topics: readonly Topic[]
  memory: readonly KnowledgeMemoryRow[]
}) {
  const pages = useBrainPages(api, bootstrap)
  const headingTag = usePaneSectionTag()
  if (!brainHomeOn(bootstrap)) return null
  const rows = memory.filter((r) => r.item.state === 'active' && r.areas.includes(name))
  const page = brainPageFor(pages.data, name)
  const list: (Fact | null)[] = [
    fact('Picked up from', pickedUp(rows)),
    fact('Approved by', approvedBy(rows, topics)),
    page
      ? {
          label: 'Written up as',
          value: <AppLink href={page.href}>{`The ${page.name} Brain page`}</AppLink>,
        }
      : null,
    fact('Who gets it', whoGetsIt(rows)),
  ]
  const shown = list.filter((f): f is Fact => f !== null)
  if (shown.length === 0) return null
  return (
    <SectionCard id="knowledge-sources" title="Where its knowledge comes from" titleAs={headingTag}>
      <FactList facts={shown} layout="rows" label="Where its knowledge comes from" />
    </SectionCard>
  )
}
