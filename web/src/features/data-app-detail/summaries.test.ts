import { describe, expect, it } from 'vitest'
import { failedJobItems } from './jobNotes'
import { sectionVisibility } from './sectionVisibility'
import {
  agentsSummary,
  environmentSummary,
  filesSummary,
  jobsSummary,
  runtimeSummary,
  signalsSummary,
  tablesSummary,
} from './summaries'
import type { AgentAccess, AppSignals, DataAppJob, DataAppJobRun, DataAppTable } from './types'

const access = (enabled: boolean, allowed: { id: string }[] | null): AgentAccess =>
  ({ enabled, allowed_agents: allowed }) as AgentAccess

const run = (id: string, status: DataAppJobRun['status']): DataAppJobRun =>
  ({ id, status, started_at: '2026-11-30T10:00:00Z', summary: 'exit 1' }) as DataAppJobRun

const job = (name: string, last: DataAppJobRun | null = null): DataAppJob =>
  ({ name, last_run: last }) as DataAppJob

const table = (table_name: string): DataAppTable =>
  ({ id: table_name, table_name, columns: [], row_count: 0, size_bytes: 0 }) as DataAppTable

describe('section summaries', () => {
  it('says whether agents can read the app and how many', () => {
    expect(agentsSummary(access(false, null))).toBe('Off · no agent can read it')
    expect(agentsSummary(access(true, null))).toBe('On · every agent')
    expect(agentsSummary(access(true, []))).toBe('On · no agent picked')
    expect(agentsSummary(access(true, [{ id: 'a' }, { id: 'b' }, { id: 'c' }]))).toBe(
      'On · 3 agents',
    )
  })

  it('counts declared signals', () => {
    expect(signalsSummary({ declared: false, kinds: [] } as unknown as AppSignals)).toBe(
      'None declared',
    )
    const two = { declared: true, kinds: [{ kind: 'a' }, { kind: 'b' }] } as unknown as AppSignals
    expect(signalsSummary(two)).toBe('2 signals')
  })

  it('states the saved size and sleep time', () => {
    expect(runtimeSummary({ size: 'small', idle_timeout_s: 1800, sleep_mode: 'recreate' })).toBe(
      'Small · sleeps after 30 minutes',
    )
    expect(runtimeSummary({ size: null, idle_timeout_s: 3600, sleep_mode: 'pause' })).toBe(
      'pauses after 1 hour',
    )
  })

  it('counts variables and secrets', () => {
    expect(environmentSummary(0, 0)).toBe('No variables or secrets')
    expect(environmentSummary(2, 0)).toBe('2 variables · no secrets')
    expect(environmentSummary(0, 1)).toBe('No variables · 1 secret')
  })

  it('counts jobs and flags failed last runs', () => {
    expect(jobsSummary([])).toBe('No jobs')
    expect(jobsSummary([job('a', run('1', 'succeeded')), job('b')])).toBe('2 jobs')
    expect(
      jobsSummary([job('a', run('1', 'failed')), job('b', run('2', 'succeeded')), job('c')]),
    ).toBe('3 jobs · last run failed')
    expect(jobsSummary([job('a', run('1', 'failed')), job('b', run('2', 'lost'))])).toBe(
      '2 jobs · 2 failed',
    )
  })

  it('names a single table and counts several', () => {
    expect(tablesSummary([])).toBe('No tables')
    expect(tablesSummary([table('ar_customers')])).toBe('1 table · ar_customers')
    expect(tablesSummary(['a', 'b', 'c', 'd'].map(table))).toBe('4 tables')
  })

  it('counts files', () => {
    expect(filesSummary({ count: 0, files: [], total_bytes: 0 })).toBe('No files')
    expect(filesSummary({ count: 2, files: [], total_bytes: 2048 })).toMatch(/^2 files · /)
  })
})

describe('failed job notes', () => {
  it('links each failed job to its last run', () => {
    const [item] = failedJobItems([job('nightly', run('r1', 'failed'))], new Date())
    expect(item?.title).toBe('The last run of job nightly failed')
    expect(item?.action).toEqual({ label: 'Show the run', href: '?job=nightly&job_run=r1#jobs' })
  })
})

describe('section visibility', () => {
  const hosted: Parameters<typeof sectionVisibility>[0] = {
    kind: 'hosted',
    my_role: 'owner',
    is_draft: false,
    repo_mode: 'internal',
  }

  it('shows the settings sections only to someone who manages the app', () => {
    const viewer = sectionVisibility(hosted, { canManage: false, agentAccess: true })
    expect(viewer).toEqual({
      agents: false,
      signals: true,
      settings: false,
      jobs: false,
      tables: false,
      files: false,
    })
    const owner = sectionVisibility(hosted, { canManage: true, agentAccess: true })
    expect(Object.values(owner).every(Boolean)).toBe(true)
  })

  it('keeps agents from a collaborator', () => {
    const collaborator = { ...hosted, my_role: 'collaborator' as const }
    expect(sectionVisibility(collaborator, { canManage: true, agentAccess: true }).agents).toBe(
      false,
    )
  })
})
