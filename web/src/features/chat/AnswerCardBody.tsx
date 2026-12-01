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
  const lastProse = pieces.reduce((last, piece, at) => (piece.kind === 'view' ? last : at), -1)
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
          target={bubbleTarget(turnId, split.headline, linkText(split.headline))}
          extra={lastProse < 0 ? extra : undefined}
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
            target={bubbleTarget(turnId, piece.text, shown)}
            extra={at === lastProse ? extra : undefined}
          >
            <TextBubble>{markdown}</TextBubble>
          </ReactableBubble>
        )
      })}
      {!next && <AnswerBasedOn card={card} chooser={chooser} />}
    </div>
  )
}
