import { AnswerSources } from '@keboola/design'
import {
  BookOpen,
  ChartLine,
  File,
  FileText,
  Flag,
  Lightbulb,
  NotebookText,
  Table2,
} from '@keboola/design/icons'
import { useId, useState, type ReactNode } from 'react'
import {
  ChatAnswerFoot,
  ChatFootPanel,
  ChatFootToggle,
  ChatFootToggles,
  useLookNext,
} from '../../patterns'
import { derivedClaims, mergeClaims, trailSteps } from './trailSteps'
import { AssumptionsList } from './AssumptionsList'
import { claimRefOf, type Citations } from './citation'
import { FactsScopeLine } from './FactsScopeLine'
import { factsScopeOf } from './factsScope'
import type { ChatMessage, ToolPart } from './model'
import { messageText } from './segments'
import {
  assumptionsOf,
  claimHref,
  claimKindWord,
  claimLabel,
  claimState,
  claimTitle,
  JUDGMENT_TITLE,
  judgedCount,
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
  const next = useLookNext()
  const [assumptionsOpen, setAssumptionsOpen] = useState(false)
  const assumptionsId = useId()
  const scope = factsScopeOf(message.parts)
  const steps = trailSteps(message.parts.filter((p): p is ToolPart => p.type === 'tool'))
  const claims = mergeClaims(message.sources?.claims ?? [], derivedClaims(steps))
  const show = showsSourcesRow(
    { declared: message.sources?.declared ?? false, claims },
    messageText(message.parts),
  )
  if (!show.sources && !show.assumptions && !scope) return null
  const assumptions = assumptionsOf(claims)
  const judged = judgedCount(assumptions)
  const toggles = show.assumptions ? (
    <ChatFootToggles>
      <ChatFootToggle
        icon={<Lightbulb aria-hidden />}
        label={assumptions.length === 1 ? '1 assumption' : `${assumptions.length} assumptions`}
        note={judged > 0 ? `${judged} on own judgment` : undefined}
        noteTitle={JUDGMENT_TITLE}
        open={assumptionsOpen}
        controls={assumptionsId}
        onToggle={() => setAssumptionsOpen((value) => !value)}
      />
    </ChatFootToggles>
  ) : null
  return (
    <ChatAnswerFoot
      row={
        <>
          {show.sources && (
            <AnswerSources
              label="Sources"
              emptyLabel="none declared"
              visibleCount={SOURCES_VISIBLE}
              verifiedStyle={next ? 'quiet' : undefined}
              trailing={next ? toggles : undefined}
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
          {(!show.sources || !next) && toggles}
        </>
      }
    >
      {show.assumptions && (
        <ChatFootPanel id={assumptionsId} open={assumptionsOpen}>
          <AssumptionsList assumptions={assumptions} />
        </ChatFootPanel>
      )}
      {scope && <FactsScopeLine scope={scope} />}
    </ChatAnswerFoot>
  )
}
