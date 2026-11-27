import { useMemo, type MouseEvent } from 'react'
import { AppLink, useLookNext } from '../../patterns'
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

export const AnswerCardBody = ({
  card,
  text,
  chooser,
  claims,
  citations,
  anchor,
  tile = true,
  turnId,
  identityText,
}: {
  card: AnswerCardData
  text: string
  chooser: string
  claims: readonly SourceClaim[]
  citations: Citations | undefined
  anchor: string
  tile?: boolean
  turnId?: string
  identityText?: string
}) => {
  const next = useLookNext()
  const { markdown: linked, cited } = linkBulletSources(text, claims)
  const split = splitHeadline(linked, card.headline)
  const body = split ? split.rest : linked
  const rawLinked = linkBulletSources(identityText ?? text, claims).markdown
  const rawSplit = splitHeadline(rawLinked, card.headline)
  const rawBody = rawSplit ? rawSplit.rest : rawLinked
  const rawPieces = answerPieces(rawBody)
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
          target={bubbleTarget(turnId, split.headline, rawSplit?.headline ?? split.headline)}
        >
          <TextBubble>
            <AnswerMarkdown text={split.headline} streaming={false} components={components} />
          </TextBubble>
        </ReactableBubble>
      )}
      {tile && <AnswerCardTile card={card} />}
      {body &&
        answerPieces(body).map((piece, at, pieces) => {
          const raw = rawPieces.length === pieces.length ? rawPieces[at] : undefined
          const markdown = (
            <AnswerMarkdown text={piece.text} streaming={false} rawSvg components={components} />
          )
          return piece.kind === 'view' ? (
            <div key={at}>{markdown}</div>
          ) : (
            <ReactableBubble
              key={at}
              target={bubbleTarget(
                turnId,
                piece.text,
                raw?.kind === 'prose' ? raw.text : piece.text,
              )}
            >
              <TextBubble>{markdown}</TextBubble>
            </ReactableBubble>
          )
        })}
      {!next && <AnswerBasedOn card={card} chooser={chooser} />}
    </div>
  )
}
