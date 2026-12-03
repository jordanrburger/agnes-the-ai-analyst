import { CodeBlock, FactList } from '../../patterns'
import type { ApprovalPreview } from './approvalPreview'
import { ApprovalPreviewCard } from './ApprovalPreviewCard'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const MUTED = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export const previewHasSummary = (preview: ApprovalPreview) =>
  (preview.factsOpen === true && preview.facts.length > 0) ||
  preview.notes.length > 0 ||
  Boolean(preview.listing) ||
  Boolean(preview.queriesNote) ||
  Boolean(preview.link)

export const previewHasDetails = (preview: ApprovalPreview) =>
  (preview.factsOpen !== true && preview.facts.length > 0) ||
  Boolean(preview.card) ||
  Boolean(preview.markdownExport) ||
  preview.queries.length > 0

// Short values sit two to a row, label over value; a sentence (a reason) gets the full width.
const WIDE_VALUE = 32

const AppFacts = ({ facts }: { facts: ApprovalPreview['facts'] }) => {
  const short = facts.filter((fact) => String(fact.value).length <= WIDE_VALUE)
  const wide = facts.filter((fact) => String(fact.value).length > WIDE_VALUE)
  return (
    <div className="approval-facts">
      {short.length > 0 && <FactList label="What changes" layout="grid" facts={short} />}
      {wide.length > 0 && (
        <div className="approval-facts__wide">
          <FactList label="More of what changes" layout="grid" facts={wide} />
        </div>
      )}
    </div>
  )
}

export const ApprovalPreviewSummary = ({ preview }: { preview: ApprovalPreview }) => (
  <div className="tw:flex tw:flex-col tw:gap-2">
    {preview.factsOpen && preview.facts.length > 0 && <AppFacts facts={preview.facts} />}
    {preview.factsOpen && preview.notes.length > 0 ? (
      <p className="approval-note">{preview.notes.join(' ')}</p>
    ) : (
      preview.notes.map((note, index) => (
        <p key={index} className={MUTED}>
          {note}
        </p>
      ))
    )}
    {preview.listing && <p className={MUTED}>{preview.listing}</p>}
    {preview.queriesNote && <p className={MUTED}>{preview.queriesNote}</p>}
    {preview.link && (
      <AppLink href={preview.link.href} external className={TEXT_LINK}>
        {preview.link.label}
      </AppLink>
    )}
  </div>
)

export const ApprovalPreviewDetails = ({ preview }: { preview: ApprovalPreview }) => (
  <div className="tw:flex tw:flex-col tw:gap-2">
    {!preview.factsOpen && preview.facts.length > 0 && (
      <FactList label="Details" facts={preview.facts} />
    )}
    {preview.card && <ApprovalPreviewCard card={preview.card} />}
    {preview.markdownExport && (
      <div className="tw:flex tw:flex-col tw:gap-1">
        <CodeBlock label={preview.markdownExport.label} code={preview.markdownExport.text} wrap />
        {preview.markdownExport.cutNotice && (
          <p className={MUTED}>{preview.markdownExport.cutNotice}</p>
        )}
      </div>
    )}
    {preview.queries.map((query, index) => (
      <div key={index} className="tw:flex tw:flex-col tw:gap-1">
        <h5 className="tw:m-0 tw:text-sm tw:font-semibold">{query.name}</h5>
        {query.description && <p className={MUTED}>{query.description}</p>}
        {query.limit && <p className={MUTED}>{query.limit}</p>}
        <CodeBlock label={`Query ${query.name}`} code={query.sql} wrap />
        {query.cut && (
          <p className={MUTED}>
            The query is longer than shown here; the rest cannot be previewed.
          </p>
        )}
      </div>
    ))}
  </div>
)
