import { Badge, Button, ChatNotice } from '@keboola/design'
import { Layers } from '@keboola/design/icons'
import { Fragment } from 'react'
import { CodeBlock } from '../../patterns'
import { SidePanelSection } from '../../patterns/SidePanel'
import {
  ambiguousTitle,
  missingTitle,
  usedButUnlistedText,
  refsLabel,
  termClaim,
  verdictCopy,
  withReturn,
  type Citation,
  type ClaimRef,
} from './citation'
import { safeHref } from './sources'
import { CitationPreview } from './CitationPreview'
import type { PreviewTarget } from './sessionFiles'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const MUTED = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export const CitationBody = ({
  citation,
  claim,
  chatId,
  onFollow,
  onOpenPreview,
}: {
  citation: Citation
  claim: ClaimRef
  chatId: string | null
  onFollow: (next: ClaimRef) => void
  onOpenPreview: (target: PreviewTarget) => void
}) => {
  const usedButUnlisted = citation.status === 'missing' && claim.verified === true
  const verdict = usedButUnlisted ? null : verdictCopy(claim.verified)
  const settled = citation.status === 'ok'
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {verdict && (
        <ChatNotice tone={claim.verified === false ? 'warn' : 'info'}>{verdict}</ChatNotice>
      )}
      {citation.subtitle && citation.subtitle !== citation.title && (
        <p className="tw:m-0 tw:text-sm">
          <code>{citation.subtitle}</code>
        </p>
      )}
      {citation.defined_in_label && (
        <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-1 tw:text-sm">
          <Layers aria-hidden size={14} />
          <span>{citation.defined_in_label}</span>
          {citation.defined_in.map((model, index) => (
            <Fragment key={model.slug}>
              {index > 0 && ' · '}
              {withReturn(model.href, chatId) ? (
                <AppLink href={withReturn(model.href, chatId)} external className={TEXT_LINK}>
                  {model.title}
                </AppLink>
              ) : (
                <span>{model.title}</span>
              )}
            </Fragment>
          ))}
        </p>
      )}
      {usedButUnlisted && <ChatNotice tone="info">{usedButUnlistedText()}</ChatNotice>}
      {citation.status === 'missing' && !usedButUnlisted && (
        <ChatNotice tone="info">
          <strong>{missingTitle(citation.kind)}</strong> {citation.detail ?? ''}
        </ChatNotice>
      )}
      {citation.status === 'ambiguous' && (
        <>
          <ChatNotice tone="info">
            <strong>{ambiguousTitle(citation.kind)}</strong> {citation.detail ?? ''}
          </ChatNotice>
          {citation.candidates.length > 0 && (
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
              {citation.candidates.map((candidate, index) => {
                const meta = [candidate.collection, candidate.path].filter(Boolean).join(' — ')
                return (
                  <li
                    key={`${index}-${candidate.url ?? candidate.title}`}
                    className="tw:flex tw:flex-col"
                  >
                    {withReturn(candidate.url, chatId) ? (
                      <AppLink
                        href={withReturn(candidate.url, chatId)}
                        external
                        className={TEXT_LINK}
                      >
                        {candidate.title}
                      </AppLink>
                    ) : (
                      <span>{candidate.title}</span>
                    )}
                    {meta && <span className={MUTED}>{meta}</span>}
                  </li>
                )
              })}
            </ul>
          )}
        </>
      )}
      {citation.summary && <p className="tw:m-0 tw:text-sm">{citation.summary}</p>}
      {settled && citation.detail && <p className={MUTED}>{citation.detail}</p>}
      {citation.facts.length > 0 && (
        <dl
          className="tw:m-0 tw:grid tw:gap-x-4 tw:gap-y-1 tw:text-sm"
          style={{ gridTemplateColumns: 'max-content 1fr' }}
        >
          {citation.facts.map((fact, index) => (
            <Fragment key={`${index}-${fact.label}`}>
              <dt className="tw:text-muted-foreground">{fact.label}</dt>
              <dd className="tw:m-0">{fact.value}</dd>
            </Fragment>
          ))}
        </dl>
      )}
      {citation.blocks.map((block, index) => (
        <CodeBlock key={`${index}-${block.label}`} label={block.label} code={block.code} />
      ))}
      {citation.columns.length > 0 && (
        <SidePanelSection title={`Columns (${citation.columns.length})`}>
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0 tw:text-sm">
            {citation.columns.map((column, index) => (
              <li key={`${index}-${column.name}`} className="tw:flex tw:items-center tw:gap-2">
                <span className="tw:font-medium">{column.name}</span>
                {column.type && <span className="tw:text-muted-foreground">{column.type}</span>}
                {column.masked && <Badge color="gray-inverse">masked</Badge>}
              </li>
            ))}
          </ul>
        </SidePanelSection>
      )}
      {citation.lists.map((list, index) => (
        <SidePanelSection key={`${index}-${list.label}`} title={list.label}>
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0 tw:text-sm">
            {list.items.map((item, at) => (
              <li key={`${at}-${item}`}>{list.code ? <code>{item}</code> : item}</li>
            ))}
          </ul>
        </SidePanelSection>
      ))}
      {citation.terms.length > 0 && (
        <SidePanelSection title={refsLabel(citation)}>
          <div className="tw:flex tw:flex-wrap tw:gap-2">
            {citation.terms.map((term, index) => {
              const next = termClaim(term)
              return next ? (
                <Button
                  key={`${index}-${term.label}`}
                  variant="secondary"
                  size="small"
                  onClick={() => onFollow(next)}
                >
                  {term.label}
                </Button>
              ) : (
                <span
                  key={`${index}-${term.label}`}
                  title="No definition with this name"
                  className={MUTED}
                >
                  {term.label}
                </span>
              )
            })}
          </div>
        </SidePanelSection>
      )}
      {safeHref(citation.preview?.url) && citation.preview && (
        <CitationPreview url={citation.preview.url} title={citation.title} onOpen={onOpenPreview} />
      )}
    </div>
  )
}
