import { describe, expect, it } from 'vitest'
import {
  grantImpact,
  grantProblem,
  instanceDefinition,
  jobsOfDefinition,
  SCHEDULE_PATTERN,
  serviceAppsOf,
  workflowNameOf,
} from './instanceJob'
import type { DataAppRow, WorkflowShow } from './types'

const draft = {
  app: 'iwf-test',
  appName: 'IWF test',
  job: 'ping',
  goal: '',
  starts: 'manual' as const,
  schedule: '',
  minutes: 9,
}

function app(overrides: Partial<DataAppRow>): DataAppRow {
  return {
    slug: 'iwf-test',
    name: 'IWF test',
    repo_mode: 'git',
    data_identity: 'service_account',
    service_account: { id: 'sa-1', name: 'iwf-test', active: true },
    ...overrides,
  } as DataAppRow
}

function starts(job: string) {
  return { do: [{ run_job: { call: 'app.run_job', input: { app: 'iwf-test', job } } }] }
}

function show(overrides: Partial<WorkflowShow>): WorkflowShow {
  return {
    instance: true,
    job_grant: null,
    active_version: null,
    versions: [{ version_number: 1 }],
    version: {
      version_number: 1,
      definition: starts('ping'),
    },
    ...overrides,
  } as unknown as WorkflowShow
}

const grant = {
  app_id: 'a1',
  app_slug: 'iwf-test',
  job_name: 'ping',
  service_account_id: 'sa-1',
  granted_by: 'admin1',
  granted_at: '2026-11-17T10:00:00Z',
}

describe('service workflow definition', () => {
  it('holds one app.run_job step with the time limit and the start', () => {
    const manual = instanceDefinition(draft)
    expect(manual).toContain('workflow: iwf-test-ping')
    expect(manual).toContain('goal: "Start the ping job of IWF test"')
    expect(manual).toContain('trigger: manual')
    expect(manual).toContain('budget:\n  usd: 1\n  minutes: 9')
    expect(manual).toContain('      call: app.run_job\n      approval: none')
    expect(manual).toContain('        app: "iwf-test"\n        job: "ping"')
    const scheduled = instanceDefinition({ ...draft, starts: 'schedule', schedule: ' every 15m ' })
    expect(scheduled).toContain('trigger:\n  schedule: "every 15m"')
    expect(
      jobsOfDefinition({
        do: [{ run_job: { action: 'app.run_job', input: { app: 'x', job: 'y' } } }],
      }),
    ).toEqual([{ app: 'x', job: 'y' }])
  })

  it('names the workflow within the DSL pattern', () => {
    expect(workflowNameOf('My_App', 'Sync All')).toBe('my-app-sync-all')
    expect(workflowNameOf('--', '__')).toBe('instance-job')
    expect(workflowNameOf('a'.repeat(70), 'b')).toMatch(/^[a-z0-9][a-z0-9-]{0,62}$/)
  })

  it('accepts only schedules the validator accepts', () => {
    const ok = new RegExp(SCHEDULE_PATTERN)
    for (const good of ['every 15m', 'every 120m', 'every 2h', 'after 1m', 'cron 0 5 * * *'])
      expect(ok.test(good)).toBe(true)
    for (const bad of ['every 5m', 'every 0h', 'daily', 'cron 0 5 * *'])
      expect(ok.test(bad)).toBe(false)
  })
})

describe('service apps', () => {
  it('lists only apps bound to an active service account', () => {
    const rows = serviceAppsOf([
      app({ slug: 'b', name: 'Beta' }),
      app({ slug: 'a', name: 'Alpha' }),
      app({ slug: 'off', service_account: { id: 'sa-2', name: null, active: false } }),
      app({ slug: 'owner', data_identity: 'owner', service_account: null }),
      app({ slug: 'draft', is_draft: true }),
    ])
    expect(rows.map((row) => row.slug)).toEqual(['a', 'b'])
    expect(rows[0]).toMatchObject({ accountId: 'sa-1', accountName: 'iwf-test' })
  })
})

describe('grant problem', () => {
  it('says when no job or another job is granted', () => {
    expect(grantProblem(show({}))).toContain('until it is granted ping of iwf-test')
    expect(grantProblem(show({ job_grant: grant }))).toBeNull()
    expect(grantProblem(show({ job_grant: { ...grant, job_name: 'fail' } }))).toContain(
      'it is granted fail of iwf-test',
    )
    expect(grantProblem(show({ instance: false }))).toBeNull()
  })

  it('asks to grant together with activating when only a newer saved version needs the job', () => {
    const newer = show({
      job_grant: grant,
      active_version: 1,
      versions: [
        { version_number: 2 },
        { version_number: 1 },
      ] as unknown as WorkflowShow['versions'],
      version: {
        version_number: 2,
        definition: starts('fail'),
      } as unknown as WorkflowShow['version'],
    })
    expect(grantProblem(newer)).toContain('Grant fail and activate version 2 in one step')
    expect(grantImpact(newer, starts('ping'), { app: 'iwf-test', job: 'fail' })).toEqual({
      breaks: { version: 1, job: { app: 'iwf-test', job: 'ping' } },
      activates: 2,
    })
    expect(grantImpact(newer, starts('ping'), { app: 'iwf-test', job: 'ping' })).toEqual({
      breaks: null,
      activates: null,
    })
    expect(grantImpact(newer, starts('ping'), { app: 'iwf-test', job: 'other' })).toEqual({
      breaks: { version: 1, job: { app: 'iwf-test', job: 'ping' } },
      activates: null,
    })
  })
})
