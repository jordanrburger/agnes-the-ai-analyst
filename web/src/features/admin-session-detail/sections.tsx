import { AppLink } from '../../patterns/AppLink'
import type { ReactNode } from 'react'
import { Button } from '@keboola/design'
import {
  FactList,
  Note,
  Timestamp,
  TranscriptView,
  type DetailHeader,
  type DetailSection,
  type Fact,
} from '../../patterns'
import type { SessionTranscript } from './api'
import { formatNumber } from '../../patterns/numberFormat'

function fmtSeconds(s: number | null | undefined): string | null {
  if (s == null) return null
  if (s < 60) return `${Math.round(s)}s`
  if (s < 3600) return `${Math.round(s / 60)}m`
  return `${formatNumber(s / 3600, { digits: 1, fixed: true })}h`
}

function fmtCount(n: number | null | undefined): string | null {
  return n == null ? null : formatNumber(n)
}

function downloadHref(d: SessionTranscript): string {
  return `/api/admin/sessions/${encodeURIComponent(d.username)}/${encodeURIComponent(d.session_file)}/download`
}

export function transcriptHeader(d: SessionTranscript): DetailHeader {
  return {
    eyebrow: 'Activity center',
    title: 'Session transcript',
    subtitle: `${d.username}/${d.session_file}`,
    back: { href: '/admin/sessions', label: 'Analyst sessions' },
    secondaryAction: (
      <Button asChild variant="secondary">
        <AppLink href={downloadHref(d)} download>
          Download .jsonl
        </AppLink>
      </Button>
    ),
  }
}

export function transcriptNotes(d: SessionTranscript) {
  if (d.freshness?.verified !== false) return null
  return (
    <Note tone="warn" heading="This transcript could not be verified">
      {[d.freshness.reason, d.freshness.hint].filter(Boolean).join(' ')}
    </Note>
  )
}

function summaryFacts(d: SessionTranscript): Fact[] {
  const s = d.summary
  const m = d.session_meta
  const facts: [string, ReactNode][] = [
    ['Started', s.started_at && <Timestamp value={s.started_at} />],
    ['Ended', s.ended_at && <Timestamp value={s.ended_at} />],
    ['Wall time', fmtSeconds(s.wall_seconds)],
    ['Active time', fmtSeconds(s.active_seconds)],
    ['Prompts', fmtCount(s.user_messages)],
    ['Tool calls', fmtCount(d.counts.tool_calls)],
    ['Tool errors', fmtCount(d.counts.tool_errors)],
    ['MCP calls', fmtCount(d.counts.mcp_calls)],
    ['Models', m.models?.length ? m.models.join(', ') : s.primary_model],
    ['Tokens', d.tokens ? fmtCount(d.tokens.total) : null],
    ['Working directory', m.cwd],
    ['Git branch', m.git_branch],
    ['CLI version', m.cli_version],
    ['Session ID', m.session_id ?? s.session_id],
  ]
  return facts.filter((f) => Boolean(f[1])).map(([label, value]) => ({ label, value }))
}

export function transcriptSections(d: SessionTranscript): DetailSection[] {
  const turnCosts = Object.fromEntries(d.turn_costs.map((t) => [t.turn_key, t.cost_usd ?? null]))
  return [
    {
      id: 'session-transcript',
      title: 'Conversation',
      frame: false,
      body: <TranscriptView events={d.events} turnCosts={turnCosts} />,
    },
  ]
}

const ACTIVITY_WINDOWS = [60, 360, 1440, 10080, 43200]

function activityHref(d: SessionTranscript): string | null {
  const { user_id, started_at } = d.summary
  if (!user_id || !started_at) return null
  const started = new Date(started_at).getTime()
  if (Number.isNaN(started)) return null
  const minutesBack = (Date.now() - started) / 60000
  const window = ACTIVITY_WINDOWS.find((w) => w >= minutesBack + 5) ?? 43200
  return `/admin/activity?user_id=${encodeURIComponent(user_id)}&window=${window}`
}

export function transcriptAside(d: SessionTranscript): DetailSection[] {
  const activity = activityHref(d)
  return [
    {
      id: 'session-summary',
      title: 'Session',
      actions: activity ? (
        <Button asChild size="small" variant="secondary">
          <AppLink href={activity}>Activity timeline</AppLink>
        </Button>
      ) : undefined,
      body: <FactList facts={summaryFacts(d)} />,
    },
  ]
}
