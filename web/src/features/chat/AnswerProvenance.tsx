import { AnswerSources } from '@keboola/design'
import {
  BookOpen,
  ChartLine,
  File,
  FileText,
  Flag,
  NotebookText,
  Table2,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AssumptionsRow } from './AssumptionsRow'
import { claimRefOf, type Citations } from './citation'
import { FactsScopeLine } from './FactsScopeLine'
import { factsScopeOf } from './factsScope'
import type { ChatMessage } from './model'
import { messageText } from './segments'
import {
  assumptionsOf,
  claimHref,
  claimKindWord,
  claimLabel,
  claimState,
  claimTitle,
  provenanceOf,
  showsSourcesRow,
  SOURCES_VISIBLE,
} from './sources'

const ICON_SIZE = 14

const ICONS: Readonly<Record<string, ReactNode>> = {
  table: <Table2 aria-hidden size={ICON_SIZE} />,
  metric: <ChartLine aria-hidden size={ICON_SIZE} />,
  glossary: <BookOpen aria-hidden size={ICON_SIZE} />,
  document: <FileText aria-hidden size={ICON_SIZE} />,
  artifact: <File aria-hidden size={ICON_SIZE} />,
  memory: <NotebookText aria-hidden size={ICON_SIZE} />,
  decision: <Flag aria-hidden size={ICON_SIZE} />,
}

export const AnswerProvenance = ({
  message,
  citations,
}: {
  message: ChatMessage
  citations: Citations | undefined
}) => {
  const scope = factsScopeOf(message.parts)
  const claims = message.sources?.claims ?? []
  const show = message.sources
    ? showsSourcesRow({ declared: message.sources.declared, claims }, messageText(message.parts))
    : { sources: false, assumptions: false }
  if (!show.sources && !show.assumptions && !scope) return null
  const assumptions = assumptionsOf(claims)
  const assumptionsRow = show.assumptions ? <AssumptionsRow assumptions={assumptions} /> : null
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {show.sources && (
        <AnswerSources
          label="Sources"
          emptyLabel="none declared"
          visibleCount={SOURCES_VISIBLE}
          footnote={assumptionsRow}
          sources={provenanceOf(claims).map((claim, index) => {
            const href = claimHref(claim)
            const ref = claimRefOf(claim)
            return {
              id: `${index}-${claim.kind}-${claim.ref}`,
              label: claimLabel(claim),
              state: claimState(claim),
              kind: claimKindWord(claim),
              icon: ICONS[claim.kind],
              href: href || undefined,
              external: claim.kind === 'artifact' && href !== '',
              title: claimTitle(claim),
              onClick:
                ref && citations
                  ? () => citations.onOpen(ref, `${message.id}:${index}`)
                  : undefined,
            }
          })}
        />
      )}
      {!show.sources && assumptionsRow}
      {scope && <FactsScopeLine scope={scope} />}
    </div>
  )
}
