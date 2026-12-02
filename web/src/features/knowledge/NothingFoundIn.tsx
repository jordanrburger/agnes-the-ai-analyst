import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'
import { AppLink } from '../../patterns'
import { useKnowledgeMatches } from './needsYou'
import { knowledgeTabHref, knowledgeTabs, type KnowledgeTabId } from './tabs'

const NAMES: Record<KnowledgeTabId, string> = {
  all: 'Brain',
  topics: 'Topics',
  definitions: 'Semantic layer',
  decisions: 'Decisions',
  memory: 'Company memory',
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
    <>
      {q
        ? `Nothing in ${NAMES[tab]} matches “${q}”.`
        : `Nothing in ${NAMES[tab]} matches the filters.`}
      {q && others.length > 0 ? (
        <>
          {' Try '}
          {others.map((id, i) => (
            <span key={id}>
              {i > 0 ? ', ' : ''}
              <AppLink href={knowledgeTabHref(id, q)}>{`${NAMES[id]} (${matches?.[id]})`}</AppLink>
            </span>
          ))}
          .
        </>
      ) : null}
    </>
  )
}
