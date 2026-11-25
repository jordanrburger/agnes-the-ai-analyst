import { describe, expect, it } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import { agentFix, approvalTarget, connectionSource, fixFrom, scheduleFix } from './model'

function schedule(over: Partial<ScheduleRow> = {}): ScheduleRow {
  return {
    id: 'sch_1',
    agent_id: 'ag_1',
    agent_name: 'Pipeline watcher',
    agent_slug: 'pipeline-watcher',
    agent_initials: 'PW',
    agent_is_draft: false,
    agent_kind: 'named',
    attention_count: 1,
    attention_run_ids: ['run_1'],
    attention_summary: {
      all_failed: true,
      count: 1,
      last_status: 'failed',
      last_error_code: 'rate_limit',
      fix: { kind: 'retry', label: 'Try again — the model was busy', href: null },
    },
    connection_issues: [],
    enabled: true,
    name: 'Morning',
    run_count: 3,
    schedule: 'daily 06:00',
    ...over,
  } as ScheduleRow
}

describe('approvalTarget', () => {
  it.each([
    [
      'an approvals link',
      '/agents?open=ag_1&section=approvals&tool=slack__post',
      { agentId: 'ag_1', tool: 'slack__post' },
    ],
    ['another section', '/agents?open=ag_1&section=execution', null],
    ['an approvals link without a tool', '/agents?open=ag_1&section=approvals', null],
    ['no link', null, null],
  ] as const)('reads %s', (_name, href, expected) => {
    expect(approvalTarget(href)).toEqual(expected)
  })
})

describe('connectionSource', () => {
  it.each([
    ['a Plugins panel link', '/plugins?sel=mcp_source%3Asrc_9', 'src_9'],
    ['a reconnect link', '/settings/connections?source=src_9', 'src_9'],
    ['a link to another kind', '/plugins?sel=skill%3Ax', null],
    ['no link', undefined, null],
  ] as const)('reads %s', (_name, href, expected) => {
    expect(connectionSource(href)).toBe(expected)
  })
})

describe('scheduleFix', () => {
  it('retries a transient failure in place', () => {
    expect(scheduleFix(schedule())).toMatchObject({
      kind: 'retry',
      label: 'Retry',
      slug: 'pipeline-watcher',
      scheduleId: 'sch_1',
      agentName: 'Pipeline watcher',
      runId: 'run_1',
    })
  })

  it('clears a whole schedule only when a retry supersedes failures alone', () => {
    const summary = {
      all_failed: true,
      count: 2,
      last_status: 'failed',
      fix: { kind: 'retry' as const, label: 'Try again', href: null },
    }
    const many = { attention_count: 2, attention_run_ids: ['run_1', 'run_2'] }
    expect(scheduleFix(schedule({ ...many, attention_summary: summary }))).toMatchObject({
      settles: true,
    })
    const mixed = scheduleFix(
      schedule({ ...many, attention_summary: { ...summary, all_failed: false } }),
    )
    expect(mixed?.settles).toBeUndefined()
    expect(mixed?.runId).toBeUndefined()
  })

  it('allows the tool a flagged run needed', () => {
    const fix = scheduleFix(
      schedule({
        attention_summary: {
          all_failed: false,
          count: 1,
          last_status: 'needs_attention',
          fix: {
            kind: 'section',
            label: 'Allow the tool it needed',
            href: '/agents?open=ag_1&section=approvals&tool=post_message',
          },
        },
      }),
    )
    expect(fix).toMatchObject({ kind: 'allow_tool', agentId: 'ag_1', tool: 'post_message' })
  })

  it('signs in again when an OAuth sign-in expired', () => {
    const fix = scheduleFix(
      schedule({
        attention_summary: {
          all_failed: true,
          count: 1,
          last_status: 'failed',
          last_error_code: 'mcp_auth_failed',
          fix: { kind: 'conversation', label: 'Open the conversation', href: '/chat?session=s' },
        },
        connection_issues: [
          {
            id: 'src_9',
            name: 'Salesforce',
            kind: 'expired',
            auth_kind: 'oauth',
            href: '/plugins',
          },
        ],
      }),
    )
    expect(fix).toMatchObject({ kind: 'sign_in', sourceId: 'src_9', label: 'Sign in again' })
  })

  it('links to the connection when the sign-in is a pasted token', () => {
    const fix = scheduleFix(
      schedule({
        attention_summary: {
          all_failed: true,
          count: 1,
          last_status: 'failed',
          last_error_code: 'mcp_auth_failed',
          fix: null,
        },
        connection_issues: [
          { id: 'src_9', name: 'Jira', kind: 'expired', auth_kind: 'secret', href: '/plugins?x' },
        ],
      }),
    )
    expect(fix).toMatchObject({ kind: 'open', label: 'Reconnect', href: '/plugins?x' })
  })

  it('answers a question in its conversation', () => {
    const fix = scheduleFix(
      schedule({
        attention_summary: {
          all_failed: false,
          count: 1,
          last_status: 'needs_input',
          fix: { kind: 'conversation', label: 'Answer it', href: '/chat?session=s1' },
        },
      }),
    )
    expect(fix).toMatchObject({ kind: 'answer', href: '/chat?session=s1' })
  })
})

describe('fixFrom', () => {
  it('cannot retry without a schedule to run again', () => {
    expect(
      fixFrom({ fix: { kind: 'retry', label: 'Try again', href: null } }, { agentId: 'ag_1' }),
    ).toBeNull()
  })
})

describe('agentFix', () => {
  it('prefers a one-click fix among an agent’s asking schedules', () => {
    const answer = schedule({
      id: 'sch_2',
      attention_summary: {
        all_failed: false,
        count: 1,
        last_status: 'needs_input',
        fix: { kind: 'conversation', label: 'Answer it', href: '/chat?session=s1' },
      },
    })
    const { fix, schedules } = agentFix('ag_1', [answer, schedule(), schedule({ agent_id: 'x' })])
    expect(fix?.kind).toBe('retry')
    expect(schedules.map((s) => s.id)).toEqual(['sch_2', 'sch_1'])
  })
})
