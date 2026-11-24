import type { ReactNode } from 'react'
import {
  AppLink,
  CollapsibleList,
  Note,
  ScoreBadge,
  ScoreBar,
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

function Components({ report }: { report: QualityReport }) {
  const parts = report.components ?? []
  if (parts.length === 0) return null
  return (
    <CollapsibleList
      label={`${report.source.name} parts`}
      initialCount={parts.length}
      wrap
      items={parts.map((c, i) => ({
        id: `component-${i}`,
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
            <dl className="tw:m-0 tw:grid tw:grid-cols-[1fr_auto] tw:gap-x-4 tw:gap-y-1 tw:text-sm">
              {(c.items ?? []).map((item, j) => (
                <div key={j} className="tw:contents">
                  <dt className="tw:text-muted-foreground">{item.label}</dt>
                  <dd className="tw:m-0 tw:text-right tw:tabular-nums">{itemText(item)}</dd>
                </div>
              ))}
            </dl>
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
      <div className="tw:flex tw:flex-col tw:gap-1">
        <div className="tw:flex tw:items-baseline tw:gap-2">
          {report.score ? (
            <span className="tw:text-2xl tw:font-semibold tw:tabular-nums">
              {formatNumber(report.score.value, { digits: 1 })}
              <span className="tw:text-sm tw:font-normal tw:text-muted-foreground">
                {' '}
                / {formatNumber(report.score.max)}
              </span>
            </span>
          ) : null}
          <span className="tw:font-medium">{report.grade.label}</span>
          <span className="tw:text-sm tw:text-muted-foreground">{report.source.name}</span>
        </div>
        {report.summary ? <p className="tw:m-0">{report.summary}</p> : null}
      </div>
      <Components report={report} />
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
        <section className="tw:flex tw:flex-col tw:gap-1">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Recommendations</h3>
          <CollapsibleList
            label={`${report.source.name} recommendations`}
            initialCount={3}
            wrap
            items={recommendations.map((r, i) => ({
              id: `rec-${i}`,
              summary: (
                <span>
                  <ExternalLink href={r.link}>{r.text}</ExternalLink>
                  {r.impact ? ` · ${r.impact}` : ''}
                  {r.where ? ` · ${r.where}` : ''}
                </span>
              ),
            }))}
          />
        </section>
      ) : null}
      {findings.length > 0 ? (
        <section className="tw:flex tw:flex-col tw:gap-1">
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Findings</h3>
          <CollapsibleList
            label={`${report.source.name} findings`}
            initialCount={3}
            wrap
            items={findings.map((f, i) => ({
              id: `finding-${i}`,
              summary: <ExternalLink href={f.link}>{f.text}</ExternalLink>,
            }))}
          />
        </section>
      ) : null}
      {facts.length > 0 ? (
        <dl className="tw:m-0 tw:grid tw:grid-cols-[1fr_auto] tw:gap-x-4 tw:gap-y-1 tw:text-sm">
          {facts.map((f, i) => (
            <div key={i} className="tw:contents">
              <dt className="tw:text-muted-foreground">{f.label}</dt>
              <dd className="tw:m-0 tw:text-right">{f.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        <Timestamp value={report.measured_at} />
        {report.version ? ` · ${report.version}` : ''}
        {report.source.url ? (
          <>
            {' · '}
            <ExternalLink href={report.source.url}>{report.source.name}</ExternalLink>
          </>
        ) : null}
      </p>
    </div>
  )
}

export function qualityFact(pkg: DataPackageDetail): PageHeaderFact | null {
  const report = pkg.quality_report
  if (!report) {
    return pkg.quality_reports_shown ? { label: 'Quality', value: 'Not scored yet' } : null
  }
  return {
    label: report.source.name,
    value: (
      <ScoreBadge
        name={report.source.name}
        score={report.score}
        grade={{ label: report.grade.label, tone: report.grade.tone as ScoreTone }}
        provisional={report.provisional}
        summary={<Summary report={report} />}
      >
        <Report report={report} />
      </ScoreBadge>
    ),
  }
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
