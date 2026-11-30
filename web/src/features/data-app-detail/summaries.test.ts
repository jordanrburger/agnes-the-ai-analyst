import { describe, expect, it } from 'vitest'
import { failedJobItems } from './jobNotes'
import { sectionVisibility } from './sectionVisibility'
import { agentsSummary, environmentSummary, jobsSummary, tablesSummary } from './summaries'
import type { AgentAccess, DataAppJob, DataAppJobRun, DataAppTable } from './types'

const access = (enabled: boolean, allowed: AgentAccess['allowed_agents']): AgentAccess => ({
  enabled,
  allowed_agents: allowed,
  status: enabled ? 'ready' : 'off',
  problems: [],
  synced_at: null,
  about: null,
  metrics: [],
  charts: [],
  views: [],
  tabs: [],
})

const run = (id: string, status: DataAppJobRun['status']): DataAppJobRun => ({
  id,
  job: 'job',
  status,
  started_at: '2026-11-30T10:00:00Z',
  started_by: '',
  summary: 'exit 1',
  timeout_s: 60,
  triggered_by: 'schedule',
})

const job = (name: string, last: DataAppJobRun | null = null): DataAppJob => ({
  name,
  command: 'run',
  schedule: '0 2 * * *',
  schedule_words: 'Every day',
  timeout_s: 60,
  applies_after_publish: false,
  last_run: last,
})

const table = (name: string): DataAppTable => ({
  id: name,
  table_name: name,
  columns: [],
  row_count: 0,
  size_bytes: 0,
})

const agent = (id: string) => ({ id, slug: null, name: id })

describe('section summaries', () => {
  it('says whether agents can read the app and how many', () => {
    expect(agentsSummary(access(false, null))).toBe('Off · no agent can read it')
    expect(agentsSummary(access(true, null))).toBe('On · every agent')
    expect(agentsSummary(access(true, []))).toBe('On · no agent picked')
    expect(agentsSummary(access(true, ['a', 'b', 'c'].map(agent)))).toBe('On · 3 agents')
  })

  it('says "no" for an empty kind instead of a zero count', () => {
    expect(environmentSummary(0, 0)).toBe('No variables or secrets')
    expect(environmentSummary(2, 0)).toBe('2 variables · no secrets')
    expect(environmentSummary(0, 1)).toBe('No variables · 1 secret')
  })

  it('counts jobs and flags failed last runs', () => {
    expect(jobsSummary([job('a', run('1', 'succeeded')), job('b')])).toBe('2 jobs')
    expect(
      jobsSummary([job('a', run('1', 'failed')), job('b', run('2', 'succeeded')), job('c')]),
    ).toBe('3 jobs · last run failed')
    expect(jobsSummary([job('a', run('1', 'failed')), job('b', run('2', 'lost'))])).toBe(
      '2 jobs · 2 failed',
    )
  })

  it('names a single table and only counts several', () => {
    expect(tablesSummary([table('ar_customers')])).toBe('1 table · ar_customers')
    expect(tablesSummary(['a', 'b', 'c', 'd'].map(table))).toBe('4 tables')
  })
})

describe('failed job notes', () => {
  it('names only jobs whose last run failed and links to that run', () => {
    const items = failedJobItems(
      [job('nightly', run('r1', 'timed_out')), job('cache', run('r2', 'succeeded')), job('new')],
      new Date(),
    )
    expect(items.map((item) => item.title)).toEqual(['The last run of job nightly failed'])
    expect(items[0]?.action).toEqual({
      label: 'Show the run',
      href: '?job=nightly&job_run=r1#jobs',
    })
  })
})

describe('section visibility', () => {
  const hosted: Parameters<typeof sectionVisibility>[0] = {
    kind: 'hosted',
    my_role: 'owner',
    is_draft: false,
    repo_mode: 'internal',
  }

  it('shows a viewer only the signals summary', () => {
    expect(sectionVisibility(hosted, { canManage: false, agentAccess: true })).toEqual({
      agents: false,
      signals: true,
      settings: false,
      jobs: false,
      tables: false,
      files: false,
    })
  })

  it('keeps agents from a collaborator', () => {
    const collaborator: typeof hosted = { ...hosted, my_role: 'collaborator' }
    expect(sectionVisibility(collaborator, { canManage: true, agentAccess: true }).agents).toBe(
      false,
    )
  })
})
