import {
  FactStrip,
  Note,
  ResultTable,
  StateView,
  formatBytes,
  formatNumber,
  type StripFact,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { InventoryReportBody } from './knowledgeImportApi'

const REASONS: Record<string, string> = {
  stage_not_covered: 'Some parts could not be read, see Coverage below.',
  forbidden_objects: 'Atlassian refused access to some spaces or pages.',
  item_cap: 'The inventory reached its item limit and stopped adding.',
  truncated: 'Some lists were too long to read completely.',
  cancelled: 'The inventory was cancelled before it finished.',
  failed: 'The inventory stopped on an error before it finished.',
}

const STATE_WORDS: Record<string, string> = {
  done: 'Read',
  partial: 'Partly read',
  running: 'Reading',
  pending: 'Waiting',
  not_covered: 'Not covered',
}

const REASON_WORDS: Record<string, string> = {
  insufficient_scope: 'the Atlassian authorisation does not include it',
  forbidden: 'Atlassian refused access',
  not_found: 'Atlassian does not offer it here',
  unexpected_response: 'Atlassian answered in an unexpected way',
  redirect_refused: 'Atlassian redirected the request',
}

function totalsFacts(report: InventoryReportBody): StripFact[] {
  const { totals } = report
  const containers = totals.folders + totals.whiteboards + totals.databases + totals.embeds
  return [
    { label: 'Spaces', value: formatNumber(totals.spaces) },
    { label: 'Pages', value: formatNumber(totals.pages) },
    {
      label: 'Attachments',
      value: `${formatNumber(totals.attachments)} (${formatBytes(totals.attachment_bytes)})`,
      hint: `${formatNumber(totals.older_attachment_versions)} older versions are counted, not sized.`,
    },
    {
      label: 'Folders, whiteboards, databases, embeds',
      value: formatNumber(containers),
      wide: true,
    },
  ]
}

function accessText(space: InventoryReportBody['spaces'][number]): string {
  if (space.permissions_denied) return 'Not visible'
  const { users, groups, other } = space.read_access
  const parts = [`${users} people`, `${groups} groups`]
  if (other > 0) parts.push(`${other} other`)
  return parts.join(', ')
}

export function InventoryReportView({ report }: { report: InventoryReportBody }) {
  const reasons = report.incomplete_reasons.map((code) => REASONS[code] ?? code)
  const stages = Object.entries(report.stages)
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {report.complete === false && (
        <Note tone="warn" heading="This inventory is incomplete">
          {reasons.join(' ')}
          {report.pervasive_forbidden && ' Access was refused for a large share of what it asked.'}
        </Note>
      )}
      {report.notes.length > 0 && (
        <Note tone="neutral">
          <ul className="tw:m-0 tw:pl-4">
            {report.notes.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </Note>
      )}
      <FactStrip label="Totals" facts={totalsFacts(report)} />

      <SectionCard id="ki-coverage" title="Coverage" collapsible="open">
        <ResultTable
          label="What was read"
          columns={['Part', 'State', 'Detail']}
          rows={stages.map(([, stage]) => [
            stage.label,
            STATE_WORDS[stage.state] ?? stage.state,
            [
              stage.reason ? (REASON_WORDS[stage.reason] ?? stage.reason) : '',
              stage.forbidden ? `${stage.forbidden} refused` : '',
            ]
              .filter(Boolean)
              .join(', '),
          ])}
        />
      </SectionCard>

      <SectionCard
        id="ki-spaces"
        title="Spaces"
        meta={
          report.spaces_omitted > 0 ? `${formatNumber(report.spaces_omitted)} more not shown` : null
        }
        collapsible="open"
      >
        <ResultTable
          label="Spaces visible to the connected account"
          columns={['Space', 'Pages', 'Archived', 'Attachments', 'Size', 'Read access']}
          rows={report.spaces.map((space) => [
            space.name ?? space.key ?? space.id,
            formatNumber(space.pages),
            formatNumber(space.archived_pages),
            formatNumber(space.attachments),
            formatBytes(space.attachment_bytes),
            accessText(space),
          ])}
          empty="The connected account sees no spaces."
        />
      </SectionCard>

      {report.review_groups.length > 0 && (
        <SectionCard id="ki-groups" title="Groups flagged for review" collapsible="open">
          <ResultTable
            label="Groups flagged for review"
            columns={['Group', 'Spaces with read access']}
            rows={report.review_groups.map((group) => [group.name, formatNumber(group.spaces)])}
          />
        </SectionCard>
      )}

      <SectionCard id="ki-shape" title="Shape and age" collapsible="closed">
        <ResultTable
          label="Pages by last edit"
          columns={['Last edit', 'Pages']}
          rows={report.age.map((row) => [row.label, formatNumber(row.pages)])}
          caption={`Deepest page tree: ${report.depth.max} levels. ${formatNumber(report.authors.distinct)} authors; the top five wrote ${report.authors.top_five_share_percent}% of the pages.`}
        />
      </SectionCard>

      <SectionCard id="ki-files" title="Large files" collapsible="closed">
        {report.files.over_limit_count === 0 ? (
          <StateView state="empty" message="No attachment is over the size limit." />
        ) : (
          <ResultTable
            label="Largest attachments"
            columns={['File', 'Size']}
            rows={report.files.largest.map((file) => [
              file.title ?? 'Untitled',
              formatBytes(file.bytes),
            ])}
            caption={`${formatNumber(report.files.over_limit_count)} attachments are over ${formatBytes(report.files.over_limit_bytes)}.`}
          />
        )}
      </SectionCard>

      <Note tone="neutral">{formatNumber(report.requests.count)} requests to Atlassian.</Note>
    </div>
  )
}
