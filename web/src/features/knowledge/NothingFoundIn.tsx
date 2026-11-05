import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'
import { Button } from '@keboola/design'
import { AppLink } from '../../patterns'
import { askInChat } from '../../patterns/askHandoff'
import { useKnowledgeMatches } from './needsYou'
import { knowledgeTabHref, knowledgeTabs, type KnowledgeTabId } from './tabs'

const NAMES: Record<KnowledgeTabId, string> = {
  all: 'Brain',
  topics: 'Topics',
  definitions: 'Definitions',
  decisions: 'Decisions',
  memory: 'Learned',
  data: 'Data',
  documents: 'Documents',
}

export function NothingFoundIn({ tab, term }: { tab: KnowledgeTabId; term: string }) {
  const router = useRouter()
  const context = router.options.context as { bootstrap?: Bootstrap } | undefined
  const q = term.trim()
  const matches = useKnowledgeMatches(q)
  const others = knowledgeTabs(context?.bootstrap).filter(
    (id) => id !== tab && (matches?.[id] ?? 0) > 0,
  )
  return (
    <span className="tw:flex tw:flex-col tw:items-center tw:gap-2">
      <span>
        {q
          ? `Nothing in ${NAMES[tab]} matches “${q}”.`
          : `Nothing in ${NAMES[tab]} matches the filters.`}
      </span>
      {q && matches && others.length === 0 && Object.keys(matches).length >= 2 ? (
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() =>
            void askInChat(
              `Find “${q}” in our Brain: definitions, decisions and what Agnes learned.`,
            )
          }
        >
          Ask Agnes
        </Button>
      ) : null}
      {q && others.length > 0 ? (
        <span className="tw:flex tw:flex-wrap tw:justify-center tw:gap-x-3 tw:gap-y-1">
          <span>Try</span>
          {others.map((id) => (
            <AppLink key={id} href={knowledgeTabHref(id, q)}>
              {`${NAMES[id]} (${matches?.[id]})`}
            </AppLink>
          ))}
        </span>
      ) : null}
    </span>
  )
}
