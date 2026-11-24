import type { ReactNode } from 'react'
import {
  AppLink,
  CollapsibleList,
  FactList,
  Note,
  Timestamp,
  type DetailSection,
  type PageHeaderFact,
} from '../../patterns'
import { formatNumber, formatPercent } from '../../patterns/numberFormat'
import type { components } from '../../api/schema'
import type { DataPackageDetail } from './types'

type QualityReport = components['schemas']['QualityReport']
type QualityScore = components['schemas']['QualityScore']
type QualityGrade = components['schemas']['QualityGrade']
type QualityNotice = components['schemas']['QualityNotice']

const SEVERITY_RANK: Record<string, number> = { critical: 0, warning: 1, info: 2 }

function scoreText(score: QualityScore | null | undefined): string | null {
  if (!score) return null
  return `${formatNumber(score.value, { digits: 1 })} / ${formatNumber(score.max)}`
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

function componentValue(c: components['schemas']['QualityComponent']): string {
  const score =
    c.value == null
      ? null
      : c.max != null
        ? scoreText({ value: c.value, max: c.max })
        : formatNumber(c.value, { digits: 1 })
  return [score, c.note].filter(Boolean).join(' · ') || '—'
}

function hoverSummary(report: QualityReport): ReactNode {
  const rows = (report.components ?? []).map((c) => `${c.label}: ${componentValue(c)}`)
  return [...rows, `Details are in the ${report.source.name} section below.`].join(' · ')
}

export function qualityFact(pkg: DataPackageDetail): PageHeaderFact | null {
  const report = pkg.quality_report
  if (!report) return null
  return {
    label: report.source.name,
    value: qualityLine(report.score, report.grade, report.provisional),
    hint: hoverSummary(report),
  }
}

export function tableQuality(pkg: DataPackageDetail, tableId: string): string | null {
  const entry = pkg.quality_report?.tables?.find((t) => t.table_id === tableId)
  if (!entry) return null
  return qualityLine(entry.score, entry.grade, entry.provisional) || null
}

function noticeTone(severity: string | undefined): 'danger' | 'warn' | 'neutral' {
  if (severity === 'critical') return 'danger'
  if (severity === 'warning') return 'warn'
  return 'neutral'
}

export function QualityNote({ pkg }: { pkg: DataPackageDetail }) {
  const notice = pkg.quality_report ? topNotice(pkg.quality_report) : null
  if (!notice) return null
  return (
    <Note
      tone={noticeTone(notice.severity)}
      heading={notice.label}
      action={notice.link ? { label: 'More', href: notice.link, external: true } : undefined}
    >
      {notice.text ?? ''}
    </Note>
  )
}

function breakdownItems(report: QualityReport) {
  const components = (report.components ?? []).map((c, i) => ({
    id: `component-${i}`,
    summary: (
      <span>
        {c.label}
        {c.share != null ? ` (${formatPercent(c.share / 100)} of the score)` : ''}:{' '}
        {componentValue(c)}
      </span>
    ),
    detail:
      (c.items ?? []).length > 0 ? (
        <FactList
          label={`${c.label} items`}
          facts={(c.items ?? []).map((item) => ({
            label: item.tag ? `${item.label} (${item.tag})` : item.label,
            value: itemValue(item),
          }))}
        />
      ) : undefined,
  }))
  const facts = (report.facts ?? []).map((f, i) => ({
    id: `fact-${i}`,
    summary: (
      <span>
        {f.label}: {f.value}
      </span>
    ),
  }))
  return [...components, ...facts]
}

function itemValue(item: components['schemas']['QualityItem']): string {
  if (!item.measured) return 'Not measured'
  const value =
    item.value != null && item.max != null
      ? scoreText({ value: item.value, max: item.max })
      : item.value != null
        ? formatNumber(item.value, { digits: 1 })
        : null
  const weight = item.weight != null ? `weight ${formatNumber(item.weight)}` : null
  return [value, weight].filter(Boolean).join(' · ') || '—'
}

export function qualitySections(pkg: DataPackageDetail): DetailSection[] {
  const report = pkg.quality_report
  if (!report) return []
  const recommendations = report.recommendations ?? []
  const findings = report.findings ?? []
  const breakdown = breakdownItems(report)
  const sections: DetailSection[] = [
    {
      id: 'pkg-quality',
      frame: false,
      title: report.source.name,
      meta: (
        <span>
          Measured <Timestamp value={report.measured_at} />
          {report.version ? ` · ${report.version}` : ''}
        </span>
      ),
      description: report.summary ?? undefined,
      actions: report.source.url ? (
        <ExternalLink href={report.source.url}>How the score works</ExternalLink>
      ) : undefined,
      body:
        breakdown.length > 0 ? (
          <CollapsibleList
            label={`${report.source.name} breakdown`}
            initialCount={breakdown.length}
            items={breakdown}
          />
        ) : (
          qualityLine(report.score, report.grade, report.provisional)
        ),
    },
  ]
  if (recommendations.length > 0) {
    sections.push({
      id: 'pkg-quality-recommendations',
      frame: false,
      title: 'What would raise the score',
      body: (
        <CollapsibleList
          label="What would raise the score"
          initialCount={3}
          wrap
          items={recommendations.map((r, i) => ({
            id: `rec-${i}`,
            summary: (
              <span>
                {r.impact ? `${r.impact} · ` : ''}
                <ExternalLink href={r.link}>{r.text}</ExternalLink>
                {r.where ? ` · ${r.where}` : ''}
              </span>
            ),
          }))}
        />
      ),
    })
  }
  if (findings.length > 0) {
    sections.push({
      id: 'pkg-quality-findings',
      frame: false,
      title: 'Findings',
      body: (
        <CollapsibleList
          label="Findings"
          initialCount={3}
          wrap
          items={findings.map((f, i) => ({
            id: `finding-${i}`,
            summary: <ExternalLink href={f.link}>{f.text}</ExternalLink>,
          }))}
        />
      ),
    })
  }
  return sections
}
