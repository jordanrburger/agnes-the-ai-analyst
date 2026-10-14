import { Button } from '@keboola/design'
import {
  FactList,
  Note,
  TranscriptView,
  type DetailHeader,
  type DetailSection,
  type Fact,
} from '../../patterns'
import type { SessionTranscript } from './api'

function fmtSeconds(s: number | null | undefined): string | null {
  if (s == null) return null
  if (s < 60) return `${Math.round(s)}s`
  if (s < 3600) return `${Math.round(s / 60)}m`
  return `${(s / 3600).toFixed(1)}h`
}

function fmtWhen(iso: string | null | undefined): string | null {
  if (!iso) return null
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString()
}

function fmtCount(n: number | null | undefined): string | null {
  return n == null ? null : n.toLocaleString()
}

function downloadHref(d: SessionTranscript): string {
  return `/api/admin/sessions/${encodeURIComponent(d.username)}/${encodeURIComponent(d.session_file)}/download`
}

export function transcriptHeader(d: SessionTranscript): DetailHeader {
  return {
    eyebrow: 'Activity center',
    title: 'Session transcript',
    subtitle: `${d.username}/${d.session_file}`,
    back: { href: '/admin/sessions', label: 'All sessions' },
    secondaryAction: (
      <Button asChild variant="secondary">
        <a href={downloadHref(d)} download>
          Download .jsonl
        </a>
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
  const facts: [string, string | null | undefined][] = [
    ['Started', fmtWhen(s.started_at)],
    ['Ended', fmtWhen(s.ended_at)],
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
  return facts
    .filter((f): f is [string, string] => Boolean(f[1]))
    .map(([label, value]) => ({ label, value }))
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

export function transcriptAside(d: SessionTranscript): DetailSection[] {
  return [{ id: 'session-summary', title: 'Session', body: <FactList facts={summaryFacts(d)} /> }]
}
