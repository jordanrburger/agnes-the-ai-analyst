import { Button } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import {
  AppLink,
  CollapsibleList,
  FactList,
  Note,
  ScoreBadge,
  ScoreBar,
  ScoreRing,
  SidePanel,
  SidePanelSection,
  Timestamp,
  type PageHeaderFact,
  type ScoreTone,
} from '../../patterns'
import { formatNumber, formatPercent } from '../../patterns/numberFormat'
import type { components } from '../../api/schema'
import type { DataPackageDetail } from './types'

type QualityReport = components['schemas']['QualityReport']
type QualityScore = components['schemas']['QualityScore']
type QualityGrade = components['schemas']['QualityGrade']
type QualityNotice = components['schemas']['QualityNotice']
type QualityComponent = components['schemas']['QualityComponent']
type QualityItem = components['schemas']['QualityItem']

const SEVERITY_RANK: Record<string, number> = { critical: 0, warning: 1, info: 2 }

function scoreText(score: QualityScore | null | undefined): string | null {
  if (!score) return null
  return `${formatNumber(score.value, { digits: 1 })} / ${formatNumber(score.max)}`
}

function partScore(value: number | null | undefined, max: number | null | undefined) {
  return value != null && max != null ? { value, max } : null
}

function partValue(value: number | null | undefined, max: number | null | undefined): string {
  if (value == null) return '—'
  return max != null ? (scoreText({ value, max }) ?? '—') : formatNumber(value, { digits: 1 })
}

export function qualityLine(
  score: QualityScore | null | undefined,
  grade: QualityGrade | null | undefined,
  provisional: boolean,
): string {
  const parts = [scoreText(score), grade?.label].filter((p): p is string => Boolean(p))
  if (provisional) parts.push('provisional')
  return parts.join(' · ')
}

export function topNotice(report: QualityReport): QualityNotice | null {
  const notices = report.notices ?? []
  if (notices.length === 0) return null
  return (
    [...notices].sort(
      (a, b) =>
        (SEVERITY_RANK[a.severity ?? 'info'] ?? 3) - (SEVERITY_RANK[b.severity ?? 'info'] ?? 3),
    )[0] ?? null
  )
}

function ExternalLink({
  href,
  children,
}: {
  href: string | null | undefined
  children: ReactNode
}) {
  if (!href) return <>{children}</>
  return (
    <AppLink href={href} external>
      {children}
    </AppLink>
  )
}

function noticeTone(severity: string | undefined): 'danger' | 'warn' | 'neutral' {
  if (severity === 'critical') return 'danger'
  if (severity === 'warning') return 'warn'
  return 'neutral'
}

function componentLabel(c: QualityComponent): string {
  return c.share != null ? `${c.label} · ${formatPercent(c.share / 100)}` : c.label
}

function Summary({ report }: { report: QualityReport }) {
  const parts = report.components ?? []
  if (parts.length === 0) return <p className="tw:m-0">{report.summary ?? report.grade.label}</p>
  return (
    <>
      {parts.map((c, i) => (
        <ScoreBar
          key={i}
          label={c.label}
          score={partScore(c.value, c.max)}
          value={partValue(c.value, c.max)}
          tone={report.grade.tone as ScoreTone}
        />
      ))}
    </>
  )
}

function itemText(item: QualityItem): string {
  const value = item.measured ? partValue(item.value, item.max) : '—'
  return item.tag ? `${value} · ${item.tag}` : value
}

function Breakdown({ report }: { report: QualityReport }) {
  const parts = report.components ?? []
  if (parts.length === 0) return null
  return (
    <CollapsibleList
      search={{ text: (item) => item.words, noun: { one: 'part', other: 'parts' } }}
      label={`${report.source.name} breakdown`}
      initialCount={parts.length}
      wrap
      items={parts.map((c, i) => ({
        id: `part-${i}`,
        words: [componentLabel(c), c.note ?? ''],
        summary: (
          <ScoreBar
            label={componentLabel(c)}
            score={partScore(c.value, c.max)}
            value={partValue(c.value, c.max)}
            note={c.note}
            tone={report.grade.tone as ScoreTone}
          />
        ),
        detail:
          (c.items ?? []).length > 0 ? (
            <FactList
              layout="columns"
              label={`${c.label} items`}
              facts={(c.items ?? []).map((item, j) => ({
                key: `item-${j}`,
                label: item.label,
                value: itemText(item),
              }))}
            />
          ) : undefined,
      }))}
    />
  )
}

function Report({ report }: { report: QualityReport }) {
  const notice = topNotice(report)
  const recommendations = report.recommendations ?? []
  const findings = report.findings ?? []
  const facts = report.facts ?? []
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {report.summary ? <p className="tw:m-0">{report.summary}</p> : null}
      {notice ? (
        <Note tone={noticeTone(notice.severity)} heading={notice.label}>
          {notice.text ?? ''}
          {notice.link ? (
            <>
              {' '}
              <ExternalLink href={notice.link}>{notice.link}</ExternalLink>
            </>
          ) : null}
        </Note>
      ) : null}
      {recommendations.length > 0 ? (
        <SidePanelSection title="Recommendations">
          <CollapsibleList
            search={{
              text: (item) => item.words,
              noun: { one: 'recommendation', other: 'recommendations' },
            }}
            label={`${report.source.name} recommendations`}
            initialCount={3}
            wrap
            items={recommendations.map((r, i) => ({
              id: `rec-${i}`,
              words: [r.text, r.impact ?? '', r.where ?? ''],
              summary: (
                <span>
                  <ExternalLink href={r.link}>{r.text}</ExternalLink>
                  {r.impact ? ` · ${r.impact}` : ''}
                  {r.where ? ` · ${r.where}` : ''}
                </span>
              ),
            }))}
          />
        </SidePanelSection>
      ) : null}
      {findings.length > 0 ? (
        <SidePanelSection title="Findings">
          <CollapsibleList
            search={{ text: (item) => item.words, noun: { one: 'finding', other: 'findings' } }}
            label={`${report.source.name} findings`}
            initialCount={3}
            wrap
            items={findings.map((f, i) => ({
              id: `finding-${i}`,
              words: [f.text],
              summary: <ExternalLink href={f.link}>{f.text}</ExternalLink>,
            }))}
          />
        </SidePanelSection>
      ) : null}
      {(report.components ?? []).length > 0 ? (
        <SidePanelSection title="Breakdown">
          <Breakdown report={report} />
        </SidePanelSection>
      ) : null}
      {facts.length > 0 ? (
        <FactList
          layout="columns"
          label={`${report.source.name} facts`}
          facts={facts.map((f, i) => ({ key: `fact-${i}`, label: f.label, value: f.value }))}
        />
      ) : null}
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        <Timestamp value={report.measured_at} />
        {report.version ? ` · ${report.version}` : ''}
      </p>
    </div>
  )
}

function QualityBadge({ report }: { report: QualityReport }) {
  const [open, setOpen] = useState(false)
  const grade = { label: report.grade.label, tone: report.grade.tone as ScoreTone }
  return (
    <>
      <ScoreBadge
        name={report.source.name}
        score={report.score}
        grade={grade}
        provisional={report.provisional}
        summary={<Summary report={report} />}
        onOpen={() => setOpen(true)}
      />
      <SidePanel
        open={open}
        onOpenChange={setOpen}
        title={report.source.name}
        subtitle={qualityLine(report.score, report.grade, report.provisional)}
        lead={<ScoreRing score={report.score} tone={grade.tone} provisional={report.provisional} />}
        footer={
          report.source.url ? (
            <Button asChild variant="secondary">
              <AppLink href={report.source.url} external>
                {report.source.name}
              </AppLink>
            </Button>
          ) : undefined
        }
      >
        <Report report={report} />
      </SidePanel>
    </>
  )
}

export function qualityFact(pkg: DataPackageDetail): PageHeaderFact | null {
  const report = pkg.quality_report
  if (!report) {
    return pkg.quality_reports_shown ? { label: 'Quality', value: 'Not scored yet' } : null
  }
  return { label: report.source.name, value: <QualityBadge report={report} /> }
}

function tableEntry(pkg: DataPackageDetail, tableId: string) {
  return pkg.quality_report?.tables?.find((t) => t.table_id === tableId) ?? null
}

export function tableQuality(pkg: DataPackageDetail, tableId: string): string | null {
  const entry = tableEntry(pkg, tableId)
  if (!entry) return null
  return qualityLine(entry.score, entry.grade, entry.provisional) || null
}

export function tableQualityMark(pkg: DataPackageDetail, tableId: string): ReactNode {
  const entry = tableEntry(pkg, tableId)
  const report = pkg.quality_report
  if (!entry || !report) return null
  if (!entry.grade && !entry.score) return null
  return (
    <ScoreBadge
      name={report.source.name}
      size="sm"
      score={entry.score}
      grade={{
        label: entry.grade?.label ?? '',
        tone: (entry.grade?.tone ?? 'neutral') as ScoreTone,
      }}
      provisional={entry.provisional}
    />
  )
}
