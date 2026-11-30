import { AnswerSources } from '@keboola/design'
import { Database, Lightbulb } from '@keboola/design/icons'
import { useId, useState } from 'react'
import {
  ChatAnswerFoot,
  ChatFootPanel,
  ChatFootToggle,
  ChatFootHover,
  ChatFootToggles,
  ChatSourceList,
  useLookNext,
  type ChatSourceItem,
} from '../../patterns'
import { derivedClaims, mergeClaims, trailSteps } from './trailSteps'
import { cardOf } from './answerCard'
import { AssumptionsList } from './AssumptionsList'
import { BrainSourceLines, brainSourcesOf } from './BrainSourceLines'
import { claimRefOf, type Citations } from './citation'
import { FactsScopeLine } from './FactsScopeLine'
import { factsScopeOf } from './factsScope'
import type { ChatMessage, SourceClaim, ToolPart } from './model'
import { SOURCE_ICONS } from './sourceIcons'
import {
  asOf,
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
  UNVERIFIED_TITLE,
} from './sources'
import { pluralize } from '../../patterns/pluralize'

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
  const card = next ? cardOf(message) : null
  const stated = mergeClaims(message.sources?.claims ?? [], derivedClaims(steps))
  const claims: SourceClaim[] = [
    ...stated,
    ...(card?.filters ?? [])
      .filter(
        (filter) =>
          !stated.some((claim) => claim.kind === 'assumption' && claim.ref === filter.text),
      )
      .map((filter) => ({ kind: 'assumption', ref: filter.text, origin: filter.origin ?? null })),
  ]
  const show = showsSourcesRow(claims)
  const brain = brainSourcesOf(message.sources)
  if (!show.sources && !show.assumptions && !scope && !card && brain.length === 0) return null
  const assumptions = assumptionsOf(claims)
  const judged = judgedCount(assumptions)
  const toggles = show.assumptions ? (
    <ChatFootToggles>
      <ChatFootToggle
        icon={<Lightbulb aria-hidden />}
        label={pluralize(assumptions.length, 'assumption')}
        note={judged > 0 ? `${judged} on own judgment` : undefined}
        noteTitle={JUDGMENT_TITLE}
        open={assumptionsOpen}
        controls={assumptionsId}
        onToggle={() => setAssumptionsOpen((value) => !value)}
      />
    </ChatFootToggles>
  ) : null
  if (next && citations) {
    const openSource = citations.onOpen
    const entries = provenanceOf(claims).map((claim, index) => {
      const href = claimHref(claim)
      const ref = claimRefOf(claim)
      return {
        verdict: claimState(claim),
        item: {
          id: `${index}-${claim.kind}-${claim.ref}`,
          icon: SOURCE_ICONS[claim.kind],
          label: claimLabel(claim),
          kind: claimKindWord(claim),
          href: href || undefined,
          external: claim.kind === 'artifact' && href !== '',
          ref,
          anchor: `${message.id}:${index}`,
        },
      }
    })
    const sourcesLabel = entries.length === 0 ? '' : pluralize(entries.length, 'source')
    const assumptionsLabel =
      assumptions.length === 0 ? '' : pluralize(assumptions.length, 'assumption')
    const basedOn = card
      ? [
          card.period,
          card.compare ? `compared with ${card.compare}` : '',
          card.data_as_of ? `data as of ${asOf(card.data_as_of)}` : '',
        ].filter(Boolean)
      : []
    const judgedNote = judged > 0 ? `${judged} on own judgment` : ''
    const after = [sourcesLabel && assumptionsLabel ? assumptionsLabel : '', judgedNote]
      .filter(Boolean)
      .join(' · ')
    const unchecked = entries.filter(({ verdict }) => verdict === 'unverified')
    const used = entries.filter(({ verdict }) => verdict === 'verified')
    const named = entries.filter(({ verdict }) => verdict === 'neutral')
    const items = (list: typeof entries, close: () => void): ChatSourceItem[] =>
      list.map(({ item }) => {
        const { ref, anchor, ...shown } = item
        return {
          ...shown,
          onOpen: ref
            ? () => {
                close()
                openSource(ref, anchor)
              }
            : undefined,
        }
      })
    return (
      <ChatAnswerFoot
        row={
          <ChatFootToggles>
            {!show.sources && !show.assumptions && basedOn.length === 0 ? null : (
              <ChatFootHover
                icon={sourcesLabel ? <Database aria-hidden /> : <Lightbulb aria-hidden />}
                label={sourcesLabel || assumptionsLabel || 'Based on'}
                note={unchecked.length > 0 ? `${unchecked.length} not checked` : undefined}
                noteTitle={UNVERIFIED_TITLE}
                after={after || undefined}
                title="Sources"
              >
                {(close) => (
                  <ChatSourceList
                    groups={[
                      {
                        id: 'based',
                        label: 'Based on',
                        items: [],
                        content:
                          basedOn.length > 0 ? <span>{basedOn.join(' · ')}</span> : undefined,
                      },
                      { id: 'used', label: 'Used to answer', items: items(used, close) },
                      { id: 'named', label: 'Named in the answer', items: items(named, close) },
                      {
                        id: 'unchecked',
                        label: 'Named in the answer, not checked',
                        note: 'The answer named these, but nothing opened them while answering.',
                        items: items(unchecked, close),
                      },
                      {
                        id: 'assumptions',
                        label: 'Assumptions',
                        items: [],
                        content:
                          assumptions.length > 0 ? (
                            <AssumptionsList assumptions={assumptions} />
                          ) : undefined,
                      },
                    ]}
                  />
                )}
              </ChatFootHover>
            )}
          </ChatFootToggles>
        }
      >
        {brain.length > 0 && <BrainSourceLines lines={brain} />}
        {scope && <FactsScopeLine scope={scope} />}
      </ChatAnswerFoot>
    )
  }
  return (
    <ChatAnswerFoot
      row={
        <>
          {show.sources && (
            <AnswerSources
              label="Sources"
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
                  icon: SOURCE_ICONS[claim.kind],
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
      {brain.length > 0 && <BrainSourceLines lines={brain} />}
      {scope && <FactsScopeLine scope={scope} />}
    </ChatAnswerFoot>
  )
}
