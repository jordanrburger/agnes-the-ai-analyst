import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { SidePanel, type IndexAside } from '../../patterns'
import { useDecisionActions } from '../decisions/actions'
import { decisionsApi } from '../decisions/api'
import { decisionAside } from './DecisionBody'
import { definitionAside } from './DefinitionBody'
import type { DefinitionRow } from './definitions'
import { memoryAside } from './MemoryBody'
import type { MemoryActions } from './memoryActions'
import type { CuratorReview } from './curatorReview'
import type { ReportOpener } from './panelParts'
import { knowledgePath } from './tabs'
import type { Topic } from './topics'

type PackageRef = { slug: string; name: string; href: string }

export const topicItemKey = {
  definition: (key: string) => `definition:${key}`,
  decision: (id: string) => `decision:${id}`,
  memory: (id: string) => `memory:${id}`,
}

export function TopicItemPanel({
  topic,
  sel,
  onSelect,
  api,
  bootstrap,
  memoryActions,
  role,
  usedFor,
  report,
  review,
}: {
  topic: Pick<Topic, 'definitions' | 'answers' | 'decisions' | 'memory'> | undefined
  sel: string | undefined
  onSelect: (sel: string | undefined) => void
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'user'>
  memoryActions: MemoryActions
  role: string | null
  usedFor: (row: DefinitionRow) => PackageRef[]
  report?: ReportOpener
  review?: CuratorReview
}) {
  const at = sel?.indexOf(':') ?? -1
  const kind = at > 0 ? sel!.slice(0, at) : null
  const key = at > 0 ? sel!.slice(at + 1) : null
  const definition =
    kind === 'definition'
      ? (topic?.definitions.find((d) => d.key === key) ?? topic?.answers.find((d) => d.key === key))
      : undefined
  const decision =
    kind === 'decision' ? topic?.decisions.find((d) => d.decision?.id === key) : undefined
  const memory = kind === 'memory' ? topic?.memory.find((m) => m.item.id === key) : undefined
  const viewerId = bootstrap.user.id
  const decisionActions = useDecisionActions(
    decisionsApi(api),
    decision?.decision ?? undefined,
    viewerId,
    'small',
  )
  const close = () => onSelect(undefined)

  let aside: IndexAside | null = null
  if (definition)
    aside = definitionAside({
      row: definition,
      ctx: {
        api,
        rows: topic?.definitions ?? [],
        usedIn: usedFor(definition),
        usagePending: false,
        hrefFor: (k) => `${knowledgePath('definitions')}?sel=${encodeURIComponent(k)}`,
        onOpen: (k) => onSelect(topicItemKey.definition(k)),
        viewerId,
      },
      onClose: close,
      report,
    })
  else if (decision)
    aside = decisionAside({
      row: decision,
      ctx: {
        api,
        rows: topic?.decisions ?? [],
        viewerId,
        hrefFor: (k) => `${knowledgePath('decisions')}?sel=${encodeURIComponent(k)}`,
      },
      actions: decisionActions,
      onClose: close,
      report,
    })
  else if (memory)
    aside = memoryAside({
      row: memory,
      ctx: {
        api,
        rows: topic?.memory ?? [],
        isAdmin: role === 'admin',
        reviewer: role !== null && role !== 'member',
        hrefFor: (id) => `${knowledgePath('memory')}?sel=${encodeURIComponent(id)}`,
        review,
      },
      actions: memoryActions,
      onClose: close,
      report,
    })

  return (
    <>
      <SidePanel
        open={aside?.open ?? false}
        onOpenChange={(open) => {
          if (!open) close()
        }}
        title={aside?.title ?? ''}
        subtitle={aside?.subtitle}
        lead={aside?.lead}
        footer={aside?.footer}
        bar={aside?.bar}
      >
        {aside?.content ?? null}
      </SidePanel>
      {decisionActions.dialog}
    </>
  )
}
