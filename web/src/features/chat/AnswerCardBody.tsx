import { useMemo, type MouseEvent } from 'react'
import { AppLink, useLookNext, type OverflowMenuItem } from '../../patterns'
import { AnswerMarkdown } from './AnswerMarkdown'
import type { BlockComponents } from './SealedBlock'
import { AnswerBasedOn } from './AnswerBasedOn'
import { AnswerCardTile } from './AnswerCardTile'
import { answerPieces } from './genui/fence'
import { TextBubble } from './TextBubble'
import { bubbleTarget } from './bubbleActions'
import { ReactableBubble } from './ReactableBubble'
import { CITE_PREFIX, linkBulletSources, splitHeadline, type AnswerCardData } from './answerCard'
import type { Citations } from './citation'
import type { SourceClaim } from './model'

const keep = (text: string) => text

export const cardBubbleTargets = (
  card: AnswerCardData,
  text: string,
  claims: readonly SourceClaim[],
  turnId: string | undefined,
  linkText: (text: string) => string = keep,
) => {
  const linked = linkBulletSources(text, claims).markdown
  const split = splitHeadline(linked, card.headline)
  const body = split ? split.rest : linked
  const pieces = body ? answerPieces(body) : []
  const headline = split ? bubbleTarget(turnId, split.headline, linkText(split.headline)) : null
  const bodyTargets = pieces.map((piece) =>
    piece.kind === 'view' ? null : bubbleTarget(turnId, piece.text, linkText(piece.text)),
  )
  const last = bodyTargets.reduce((found, target, at) => (target ? at : found), -1)
  return { headline, bodyTargets, menuAt: last >= 0 ? last : headline ? -1 : null }
}

export const AnswerCardBody = ({
  card,
  text,
  chooser,
  claims,
  citations,
  anchor,
  tile = true,
  turnId,
  linkText = keep,
  extra,
}: {
  card: AnswerCardData
  text: string
  chooser: string
  claims: readonly SourceClaim[]
  citations: Citations | undefined
  anchor: string
  tile?: boolean
  turnId?: string
  linkText?: (text: string) => string
  extra?: readonly OverflowMenuItem[]
}) => {
  const next = useLookNext()
  const { markdown: linked, cited } = linkBulletSources(text, claims)
  const split = splitHeadline(linked, card.headline)
  const body = split ? split.rest : linked
  const pieces = body ? answerPieces(body) : []
  const targets = cardBubbleTargets(card, text, claims, turnId, linkText)
  const components = useMemo<BlockComponents>(
    () => ({
      a: ({ href = '', children }) => {
        const claim = href.startsWith(CITE_PREFIX)
          ? cited[Number(href.slice(CITE_PREFIX.length))]
          : undefined
        const open = (event: MouseEvent<HTMLAnchorElement>) => {
          if (!citations || !claim) return
          event.preventDefault()
          citations.onOpen(claim, `${anchor}:${href}`)
        }
        return (
          <AppLink
            href={href}
            external={/^https?:\/\//.test(href)}
            externalMark={false}
            onClick={open}
          >
            {children}
          </AppLink>
        )
      },
    }),
    [cited, citations, anchor],
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3" data-answer-text>
      {split && (
        <ReactableBubble
          target={targets.headline}
          extra={targets.menuAt === -1 ? extra : undefined}
        >
          <TextBubble>
            <AnswerMarkdown
              text={linkText(split.headline)}
              streaming={false}
              components={components}
            />
          </TextBubble>
        </ReactableBubble>
      )}
      {tile && <AnswerCardTile card={card} />}
      {pieces.map((piece, at) => {
        const shown = linkText(piece.text)
        const markdown = (
          <AnswerMarkdown text={shown} streaming={false} rawSvg components={components} />
        )
        return piece.kind === 'view' ? (
          <div key={at}>{markdown}</div>
        ) : (
          <ReactableBubble
            key={at}
            target={targets.bodyTargets[at] ?? null}
            extra={at === targets.menuAt ? extra : undefined}
          >
            <TextBubble>{markdown}</TextBubble>
          </ReactableBubble>
        )
      })}
      {!next && <AnswerBasedOn card={card} chooser={chooser} />}
    </div>
  )
}
