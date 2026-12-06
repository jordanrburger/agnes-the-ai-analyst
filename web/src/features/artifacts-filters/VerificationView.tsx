import {
  AppLink,
  FactList,
  FactStrip,
  Note,
  StatusMark,
  formatNumber,
  type Fact,
  STATUS_WORDS,
  type runStatus,
} from '../../patterns'
import {
  evidenceUrl,
  verificationOf,
  type ImportRun,
  type VerificationItem,
  type VerificationResult,
  type VerificationStatus,
} from './knowledgeImportApi'

export const CATEGORY_LABELS: Record<string, string> = {
  pages: 'Pages',
  versions: 'Versions',
  content: 'Page content',
  files: 'Files',
  comments: 'Comments',
  links: 'Links',
  space_links: 'Links to pages in Spaces not imported yet',
  containers: 'Folders, whiteboards, databases and embeds',
  blog_posts: 'Blog posts',
  attachment_comments: 'Comments on files',
}

export const SOURCE_LABELS: Record<string, string> = {
  pages: 'Pages',
  containers: 'Folders, whiteboards, databases and embeds',
  blog_posts: 'Blog posts',
  page_versions: 'Page versions',
  attachments: 'Files and their versions',
  footer_comments: 'Page comments',
  inline_comments: 'Inline comments',
  replies: 'Replies',
  attachment_comments: 'Comments on files',
}

const STATUS_TEXT: Record<VerificationStatus, string> = {
  ok: 'Matches',
  missing: 'Missing',
  different: 'Different',
  unverified: 'Not verified',
  excluded: 'Left out',
}

const COUNTER_LABELS: Record<string, string> = {
  comments_clipped: 'Comments cut to fit',
  comment_dates_fallback: 'Comments dated by their last edit',
  comments_truncated: 'Replies cut',
  revisions_missing: 'Versions the import could not read',
  attachments_skipped: 'Files the import skipped',
  attachments_dropped: 'File references the import dropped',
  pages_left_out: 'Pages the import left out',
  artifacts_not_done: 'Imported items not finished',
  plan_skipped: 'Pages and folders left out by the plan',
  plan_incomplete: 'Parts of the Space the plan could not read',
}

export function differenceFact(entry: VerificationItem): Fact {
  const changed = entry.changed_since_import ? ' Changed in Confluence since the import.' : ''
  const detail = entry.detail ? `: ${entry.detail}` : ''
  return {
    key: entry.key,
    label: entry.title ? `${entry.title} (${entry.key})` : entry.key,
    value: `${STATUS_TEXT[entry.status]}${detail}${changed}`,
    tone: entry.status === 'missing' ? 'danger' : 'warn',
  }
}

export function verificationTotals(result: VerificationResult) {
  let checked = 0
  let matching = 0
  for (const counts of Object.values(result.totals)) {
    for (const [status, count] of Object.entries(counts)) {
      checked += count
      if (status === 'ok') matching += count
    }
  }
  return { checked, matching }
}

function counterFacts(result: VerificationResult): Fact[] {
  const counters = result.importer_counters ?? {}
  const facts: Fact[] = Object.entries(COUNTER_LABELS)
    .filter(([name]) => typeof counters[name] === 'number' && (counters[name] as number) > 0)
    .map(([name, label]) => ({ key: name, label, value: formatNumber(counters[name] as number) }))
  const partial = counters.partial_reasons
  if (Array.isArray(partial) && partial.length > 0) {
    facts.push({ key: 'partial', label: 'Imported partly because of', value: partial.join(', ') })
  }
  return facts
}

export function verdictMark(
  run: ImportRun,
  result: VerificationResult | null,
): ReturnType<typeof runStatus> | null {
  if (run.state !== 'done' || !result) return null
  return result.verdict === 'ready'
    ? { tone: 'ready', label: STATUS_WORDS.ready }
    : { tone: 'needs-you', label: STATUS_WORDS['needs-you'] }
}

export interface VerificationViewProps {
  run: ImportRun
  importId: string
  status: ReturnType<typeof runStatus> | null
  message: string | null
}

export function VerificationView({ run, importId, status, message }: VerificationViewProps) {
  const result = verificationOf(run)
  if (!result) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        {status && <StatusMark tone={status.tone} label={status.label} size="md" />}
        <Note tone="warn">
          {message ?? 'The check stopped before it finished. Verify the Space again.'}
        </Note>
      </div>
    )
  }
  const totals = verificationTotals(result)
  const mark = verdictMark(run, result) ?? status
  const incomplete = Object.entries(result.incomplete_reasons)
  const counters = counterFacts(result)
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {mark && <StatusMark tone={mark.tone} label={mark.label} size="md" />}
      {result.verdict === 'ready' ? (
        <Note tone="neutral" heading="Nothing lost">
          Every part of the Space was read completely and every checked item matches the import.
          This covers the {result.coverage}.
        </Note>
      ) : (
        <Note tone="warn" heading="Not ready to switch Confluence off">
          {formatNumber(result.blocking)} items need attention
          {incomplete.length > 0 ? ' and some parts of the Space were not read completely' : ''}.
          This covers the {result.coverage}.
        </Note>
      )}
      <FactStrip
        label="What was checked"
        facts={[
          { label: 'Checked', value: formatNumber(totals.checked) },
          { label: 'Matching', value: formatNumber(totals.matching) },
          { label: 'Need attention', value: formatNumber(result.blocking) },
          { label: 'Changed since the import', value: formatNumber(result.changed_since_import) },
        ]}
      />
      {incomplete.length > 0 && (
        <FactList
          label="Not read completely"
          facts={incomplete.map(([category, reasons]) => ({
            key: category,
            label: SOURCE_LABELS[category] ?? category,
            value: reasons.join('; '),
            tone: 'warn' as const,
          }))}
        />
      )}
      {Object.entries(result.differences)
        .filter(([, entries]) => entries.length > 0)
        .map(([category, entries]) => {
          const counts: Record<string, number> = result.totals[category] ?? {}
          const total = Object.entries(counts)
            .filter(([name]) => name !== 'ok')
            .reduce((sum, [, count]) => sum + count, 0)
          const more = result.truncated[category] ?? 0
          return (
            <div key={category} className="tw:flex tw:flex-col tw:gap-2">
              <FactList
                label={`${CATEGORY_LABELS[category] ?? category} (${formatNumber(Math.max(total, entries.length))})`}
                facts={entries.map(differenceFact)}
                wrapLabels
              />
              {more > 0 && (
                <Note tone="neutral">{formatNumber(more)} more are in the full check results.</Note>
              )}
            </div>
          )
        })}
      {counters.length > 0 && <FactList label="Reported by the import" facts={counters} />}
      {result.notes.map((note) => (
        <Note key={note} tone="neutral">
          {note}
        </Note>
      ))}
      {result.evidence && (
        <p>
          <AppLink href={evidenceUrl(importId, run.id)} download>
            Download the full check results, {formatNumber(result.evidence.items)} items
          </AppLink>
        </p>
      )}
    </div>
  )
}
