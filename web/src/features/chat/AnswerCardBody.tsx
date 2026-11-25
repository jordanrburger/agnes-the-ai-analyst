import { useMemo, type MouseEvent } from 'react'
import { AppLink, useLookNext } from '../../patterns'
import { AnswerMarkdown } from './AnswerMarkdown'
import type { BlockComponents } from './SealedBlock'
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
  tile = true,
}: {
  card: AnswerCardData
  text: string
  chooser: string
  claims: readonly SourceClaim[]
  citations: Citations | undefined
  anchor: string
  tile?: boolean
}) => {
  const next = useLookNext()
  const { markdown: linked, cited } = linkBulletSources(text, claims)
  const split = splitHeadline(linked, card.headline)
  const body = split ? split.rest : linked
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
      {split && <AnswerMarkdown text={split.headline} streaming={false} components={components} />}
      {tile && <AnswerCardTile card={card} />}
      {body && <AnswerMarkdown text={body} streaming={false} rawSvg components={components} />}
      {!next && <AnswerBasedOn card={card} chooser={chooser} />}
    </div>
  )
}
