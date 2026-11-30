import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { failedJobItems, jobRunHref } from './jobNotes'
import { AGENT_ACCESS_QUERY_KEY, JOBS_QUERY_KEY, TABLES_QUERY_KEY } from './keys'
import { refreshDeployedState } from './refreshDeployedState'
import { sectionVisibility } from './sectionVisibility'
import { agentsSummary, failedJobs } from './summaries'
import type { AgentAccess, DataAppJob, DataAppJobRun } from './types'

const access = (
  status: AgentAccess['status'],
  allowed: AgentAccess['allowed_agents'],
): AgentAccess => ({
  enabled: status !== 'off',
  allowed_agents: allowed,
  status,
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

const agent = (id: string) => ({ id, slug: null, name: id })

describe('agents summary', () => {
  it('names a setup blocker instead of the audience until agents can read the app', () => {
    const ready = agentsSummary(access('ready', null))
    for (const blocked of ['needs_description', 'needs_sync'] as const) {
      const everyone = agentsSummary(access(blocked, null))
      expect(everyone).not.toBe(ready)
      expect(agentsSummary(access(blocked, [agent('a'), agent('b')]))).toBe(everyone)
    }
    expect(agentsSummary(access('needs_description', null))).not.toBe(
      agentsSummary(access('needs_sync', null)),
    )
  })
})

describe('failed jobs', () => {
  it('counts only jobs whose last run failed, timed out or was lost', () => {
    const jobs = [
      job('failed', run('1', 'failed')),
      job('timed_out', run('2', 'timed_out')),
      job('lost', run('3', 'lost')),
      job('ok', run('4', 'succeeded')),
      job('running', run('5', 'running')),
      job('never'),
    ]
    expect(failedJobs(jobs).map((j) => j.name)).toEqual(['failed', 'timed_out', 'lost'])
    expect(failedJobItems(failedJobs(jobs), '').map((item) => item.id)).toEqual([
      'job-failed',
      'job-timed_out',
      'job-lost',
    ])
  })
})

describe('job run link', () => {
  it('keeps the page query and replaces only the run parameters', () => {
    const href = jobRunHref(
      '?return=%2Fartifacts%3Fq%3Dmonthly&job=old&job_run=r0',
      'nightly',
      'r1',
    )
    const [query, hash] = href.slice(1).split('#')
    const params = new URLSearchParams(query)
    expect(params.get('return')).toBe('/artifacts?q=monthly')
    expect(params.getAll('job')).toEqual(['nightly'])
    expect(params.getAll('job_run')).toEqual(['r1'])
    expect(hash).toBe('jobs')
  })
})

describe('refresh after deploy', () => {
  it('marks the jobs list and agent access stale so both follow the new code', async () => {
    const client = new QueryClient()
    client.setQueryData(JOBS_QUERY_KEY('app'), { data: [] })
    client.setQueryData(AGENT_ACCESS_QUERY_KEY('app'), { enabled: true })
    client.setQueryData(TABLES_QUERY_KEY('app'), { tables: [] })
    await refreshDeployedState(client, 'app')
    expect(client.getQueryState(JOBS_QUERY_KEY('app'))?.isInvalidated).toBe(true)
    expect(client.getQueryState(AGENT_ACCESS_QUERY_KEY('app'))?.isInvalidated).toBe(true)
    expect(client.getQueryState(TABLES_QUERY_KEY('app'))?.isInvalidated).toBe(false)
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
