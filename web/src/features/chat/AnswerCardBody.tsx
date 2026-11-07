import type { MouseEvent } from 'react'
import { AnswerMarkdown } from './AnswerMarkdown'
import { AnswerBasedOn } from './AnswerBasedOn'
import { AnswerCardTile } from './AnswerCardTile'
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
}: {
  card: AnswerCardData
  text: string
  chooser: string
  claims: readonly SourceClaim[]
  citations: Citations | undefined
  anchor: string
}) => {
  const { markdown: linked, cited } = linkBulletSources(text, claims)
  const split = splitHeadline(linked, card.headline)
  const body = split ? split.rest : linked
  const openSource = (event: MouseEvent<HTMLDivElement>) => {
    const link = event.target instanceof Element ? event.target.closest('a') : null
    const href = link?.getAttribute('href') ?? ''
    if (!citations || !href.startsWith(CITE_PREFIX)) return
    const claim = cited[Number(href.slice(CITE_PREFIX.length))]
    if (!claim) return
    event.preventDefault()
    citations.onOpen(claim, `${anchor}:${href}`)
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3" data-answer-text onClick={openSource}>
      {split && <AnswerMarkdown text={split.headline} streaming={false} />}
      <AnswerCardTile card={card} />
      {body && <AnswerMarkdown text={body} streaming={false} rawSvg />}
      <AnswerBasedOn card={card} chooser={chooser} />
    </div>
  )
}
