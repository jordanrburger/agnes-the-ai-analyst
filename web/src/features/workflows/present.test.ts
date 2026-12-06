import { describe, expect, it } from 'vitest'
import { clockWords } from '../../patterns/cadence'
import { SETTLED_TONES } from '../../patterns/statusWords'
import type { Definition, WorkflowConsent } from './types'
import {
  activationConsequences,
  activationHeadline,
  openRunsWarning,
  otherChangesText,
  stepChangeText,
} from './activationCopy'
import {
  canResume,
  consentRequestsFor,
  consentStatus,
  countSteps,
  fieldOriginFacts,
  originText,
  stepTitles,
  scheduleText,
  summarizeSteps,
  triggerText,
  workflowState,
} from './present'
import { DEFINITION_V2 } from './testing/fixtures'

describe('summarizeSteps', () => {
  const steps = summarizeSteps(DEFINITION_V2)

  it('lists steps in order with a sentence each, nested ones under their parent', () => {
    expect(steps.map((s) => s.path)).toEqual(['Read', 'Decide', 'Decide › Ask', 'Notify'])
    expect(steps[0]!.text).toBe(
      'Agent support-reviewer works on: Read the new comments and mark the real problems',
    )
    expect(steps[3]!.text).toBe('Calls slack.post_message, approved by Person')
  })

  it('counts by kind', () => {
    expect(countSteps(steps)).toEqual({ steps: 4, agents: 1, actions: 1, people: 1 })
  })
})

describe('a step title', () => {
  it('replaces the humanized name in the step path, and a blank title does not', () => {
    const found = summarizeSteps({
      do: [
        { draft_note: { agent: 'writer', title: 'Draft summary' } },
        { send_note: { agent: 'writer', title: '  ' } },
      ],
    } as never)
    expect(found.map((s) => s.path)).toEqual(['Draft summary', 'Send note'])
    expect(found.map((s) => s.name)).toEqual(['draft_note', 'send_note'])
  })
})

describe('a long agent task', () => {
  const task = `Write a plain explanation. ${'Use the reviewer feedback. '.repeat(10)}End here.`
  const [step] = summarizeSteps({ do: [{ draft: { agent: 'writer', task } }] } as never)

  it('reads in full in the step panel and clipped in the step list', () => {
    expect(step!.text).toContain('End here.')
    expect(step!.line.endsWith('…')).toBe(true)
  })

  it('leaves the step list line of other steps whole', () => {
    const branches = Object.fromEntries(
      Array.from({ length: 8 }, (_, i) => [
        `branch_with_a_long_name_${i}`,
        [{ note: { call: 'slack.post_message' } }],
      ]),
    )
    const [fork] = summarizeSteps({ do: [{ split: { fork: branches } }] } as never)
    expect(fork!.line).toBe(fork!.text)
  })
})

describe('step explanations', () => {
  const definition = {
    bindings: { reviewer: { person: 'petr@keboola.com' }, notes: { collection: 'team-notes' } },
    do: [
      {
        ask: {
          human: '$bindings.reviewer',
          task: 'pick yes or no',
          output_schema: { 'note?': 'string', verdict: ['yes', 'no'] },
        },
      },
      { both: { call: 'agnes.query', input: { sql: 'select 1 from t' }, approval: 'none' } },
      {
        background: {
          call: 'agnes.search_collection',
          input: { query: 'project', top_k: 3, collection: '$bindings.notes' },
          approval: 'none',
        },
      },
      {
        route: {
          switch: [
            { when: '$ask.output.verdict == "yes"', do: [{ both: { call: 'agnes.query' } }] },
            { default: 'end' },
          ],
        },
      },
    ],
  }
  const steps = summarizeSteps(definition as never)
  const find = (path: string) => steps.find((s) => s.path === path)!

  it('says when and to whom a person step escalates', () => {
    const escalating = (escalate: Record<string, unknown>) =>
      summarizeSteps({
        ...definition,
        bindings: { ...definition.bindings, boss: { person: 'bo@example.com' } },
        do: [{ ask: { human: '$bindings.reviewer', task: 'fine?', escalate } }],
      } as never)[0]!.details.find((detail) => detail.label === 'Escalates')
    const added = escalating({ after_hours: 24, to: 'manager' })
    expect(added?.text).toContain('24 hours')
    expect(added?.text).toContain('manager')
    const passed = escalating({ after_hours: 48, to: '$bindings.boss', mode: 'hand_over' })
    expect(passed?.text).toContain('48 hours')
    expect(passed?.text).toContain('bo@example.com')
    expect(passed?.text).not.toBe(added?.text)
    expect(escalating({})).toBeUndefined()
  })

  it('says what a person step asks, who answers, where and what the answer holds', () => {
    const ask = find('Ask')
    expect(ask.details.map((d) => d.label)).toEqual(['Asks', 'Who answers', 'Where', 'Answer'])
    expect(ask.details[0]!.text).toBe('pick yes or no')
    expect(ask.details[1]!.text).toContain('petr@keboola.com')
    expect(ask.details[2]!.text).toContain('Needs you')
    expect(ask.details[3]!.text).toBe('verdict: yes or no; note (optional)')
  })

  it('says a step for whoever started the run falls back to the owner or the named person', () => {
    const asked = (body: Record<string, unknown>) =>
      summarizeSteps({
        workflow: 'w',
        goal: 'g',
        bindings: { desk: { person: 'desk@example.com' } },
        do: [{ pick: { human: '$run.starter', task: 'Fox or Jetta?', ...body } }],
      } as never)[0]!
    const plain = asked({})
    expect(plain.text).toBe('Asks whoever started the run a question and waits for the answer')
    expect(plain.details[1]!.text).toBe(
      'Whoever started the run, as an Agnes user; a run nobody started goes to the owner',
    )
    expect(asked({ fallback: '$bindings.desk' }).details[1]!.text).toContain(
      'goes to desk@example.com',
    )
  })

  it('shows the SQL of a data query and the search of a collection search', () => {
    const query = find('Both')
    expect(query.text).toContain('read-only')
    expect(query.details).toEqual([{ label: 'Query', text: 'select 1 from t', code: true }])
    const search = find('Background')
    expect(search.details[0]).toEqual({
      label: 'Collection',
      text: 'team-notes',
      collection: 'team-notes',
    })
    expect(search.text).toContain('project')
    expect(search.text).toContain('top 3')
  })

  it('looks up only a collection its binding names', () => {
    const unbound = summarizeSteps({
      do: [{ look: { call: 'agnes.search_collection', input: { collection: '$bindings.x' } } }],
    } as never)[0]!
    expect(unbound.details[0]!.collection).toBeUndefined()
  })

  it('shows the domains and pages of a web read', () => {
    const read = summarizeSteps({
      bindings: { site: { web_domain: 'example.com' } },
      do: [
        {
          pages: {
            call: 'web.fetch',
            input: {
              domains: ['$bindings.site'],
              urls: ['https://example.com/a', 'https://example.com/b'],
            },
          },
        },
      ],
    } as never)[0]!
    expect(read.text).toContain('2 public web pages')
    expect(read.details).toEqual([
      { label: 'Domains', text: 'example.com' },
      {
        label: 'Pages',
        text: 'https://example.com/a\nhttps://example.com/b',
        lines: ['https://example.com/a', 'https://example.com/b'],
      },
    ])
  })

  it('describes a nested answer shape the way the shorthand compiler reads it', () => {
    const nested = summarizeSteps({
      do: [
        {
          ask: {
            human: 'a@b.c',
            output_schema: {
              customer: { name: 'string' },
              items: [{ sku: 'string', 'qty?': 'int' }],
              tags: ['string'],
              verdict: ['yes', 'no'],
              'note?': 'string',
            },
          },
        },
      ],
    } as never)[0]!
    expect(nested.details.find((d) => d.label === 'Answer')!.text).toBe(
      'customer: {name}; items: list of {sku, qty (optional): whole number}; tags: list of text; verdict: yes or no; note (optional)',
    )
  })

  it('reads a one-value list as a type only when the compiler does', () => {
    const odd = summarizeSteps({
      do: [
        {
          ask: { human: 'a@b.c', output_schema: { choice: [' string '], other: ['constructor'] } },
        },
      ],
    } as never)[0]!
    expect(odd.details.find((d) => d.label === 'Answer')!.text).toBe(
      'choice:  string ; other: constructor',
    )
  })

  it('names list and object inputs such as email recipients', () => {
    const mail = summarizeSteps({
      do: [
        { send: { call: 'email.send', input: { to: ['ann@x.io', 'bob@x.io'], subject: 'Hi' } } },
      ],
    } as never)[0]!
    const input = mail.details.find((d) => d.label === 'Input')!.text
    expect(input).toContain('ann@x.io, bob@x.io')
    expect(input).toContain('Hi')
  })

  it('keeps every input of a call, clipping each long one', () => {
    const long = 'x'.repeat(200)
    const call = summarizeSteps({
      do: [
        { send: { call: 'slack.post_message', input: { channel: '#a', text: long, more: long } } },
      ],
    } as never)[0]!
    const input = call.details.find((d) => d.label === 'Input')!.text
    expect(input).toContain('channel: #a')
    expect(input).toContain('more:')
    expect(input.length).toBeLessThan(200)
  })

  it('gives the step list a one-line summary that carries the cases of a switch', () => {
    const route = find('Route')
    expect(route.line).toContain('If Ask: verdict is yes → Both')
    expect(route.line).toContain('Otherwise → the run ends')
    expect(find('Ask').line).toBe(find('Ask').text)
  })

  it('reads a loop item in a switch condition as the current item', () => {
    const looped = summarizeSteps({
      do: [
        {
          each: {
            for: {
              as: 'item',
              in: '$run.input.rows',
              do: [{ pick: { switch: [{ when: '$item.active == true', do: [] }] } }],
            },
          },
        },
      ],
    } as never).find((s) => s.path === 'Each › Pick')!
    expect(looped.details[0]!.lines![0]).toContain('Current item')
  })

  it('lists the cases of a switch with their conditions and where they go', () => {
    const cases = find('Route').details[0]!
    expect(cases.lines).toEqual(['If Ask: verdict is yes → Both', 'Otherwise → the run ends'])
  })
})

describe('consentRequestsFor', () => {
  it('finds what the definition asks of this viewer, through a binding', () => {
    expect(consentRequestsFor(DEFINITION_V2, { email: 'Lender@Example.com' })).toEqual([
      { connection: 'Slack', operations: ['slack.post_message'], expires: null },
    ])
    expect(consentRequestsFor(DEFINITION_V2, { email: 'someone@example.com' })).toEqual([])
    expect(consentRequestsFor(DEFINITION_V2, { email: null })).toEqual([])
  })
})

describe('canResume', () => {
  const paused = workflowState({ paused_reason: 'x' })
  it('lets a deputy resume only what the owner or a failure limit paused', () => {
    expect(canResume(paused, 'consent_revoked', 'owner')).toBe(true)
    expect(canResume(paused, 'consent_revoked', 'deputy')).toBe(false)
    expect(canResume(paused, 'failure_threshold', 'deputy')).toBe(true)
    expect(canResume(paused, 'owner_request', 'none')).toBe(false)
    expect(canResume(workflowState({ active_version: 1 }), null, 'owner')).toBe(false)
  })
})

describe('step titles', () => {
  const titles = new Map([['draft', 'First draft']])

  it('collects titles of nested steps and skips untitled ones', () => {
    const definition = {
      do: [
        { draft: { title: 'First draft', task: 'x' } },
        { plain: { task: 'y' } },
        { group: { do: [{ inner: { title: 'Inner step', task: 'z' } }] } },
      ],
    } as never
    expect([...stepTitles(definition)]).toEqual([
      ['draft', 'First draft'],
      ['inner', 'Inner step'],
    ])
  })

  it('shows the title where a value comes from', () => {
    const source = {
      kind: 'step',
      step: 'draft',
      path: ['output', 'text'],
      producer: 'agent',
    } as never
    expect(originText(source, true, titles)).toBe('written by the agent in step First draft')
    expect(originText(source, true)).toBe('written by the agent in step Draft')
    expect(
      originText({ kind: 'step', step: 'draft', path: ['state'] } as never, false, titles),
    ).toBe('from the state of step First draft')
  })
})

describe('originText', () => {
  it('says plainly where a value comes from and never calls a step state agent-written', () => {
    expect(originText({ kind: 'fixed' })).toBe('fixed in the workflow')
    expect(originText({ kind: 'binding', binding: 'support_channel' })).toBe(
      "from the workflow's support channel setting",
    )
    expect(
      originText({ kind: 'step', step: 'assess', path: ['output', 'quotes'], producer: 'agent' }),
    ).toBe('written by the agent in step Assess (quotes)')
    expect(originText({ kind: 'step', step: 'assess', path: ['state'], producer: 'agent' })).toBe(
      'from the state of step Assess',
    )
    expect(originText({ kind: 'step', step: 'ask', path: ['output'], producer: 'person' })).toBe(
      'answered by a person in step Ask',
    )
  })

  it('tells the rework paths apart and marks what Agnes added', () => {
    expect(originText({ kind: 'rework', path: ['feedback', 'reason'] })).toBe(
      "from the reviewer's reason",
    )
    expect(originText({ kind: 'rework', path: ['feedback', 'payload'] })).toBe(
      'from the rejected draft',
    )
    expect(originText({ kind: 'added', by: 'email_sender_binding' })).toBe(
      "set by Agnes from the workflow's email sender",
    )
    expect(originText({ kind: 'unknown', root: 'x' })).toBe('where this comes from is not known')
  })

  it('matches rework paths by prefix and never reads inherited object keys', () => {
    expect(originText({ kind: 'rework', path: ['feedback', 'payload', 'text'] })).toBe(
      'from the rejected draft (text)',
    )
    expect(originText({ kind: 'rework', path: ['feedback', 'step'] })).toBe('the rejected step')
    expect(originText({ kind: 'rework', path: ['iteration'] })).toBe('the rework round')
    expect(originText({ kind: 'rework', path: ['max_repeats'] })).toBe('the rework repeat limit')
    expect(originText({ kind: 'rework', path: ['toString'] })).toBe('from the rework feedback')
    expect(originText({ kind: 'added', by: 'toString' })).toBe(
      'added by Agnes when it prepared the action',
    )
    expect(originText({ kind: 'more_fields' })).toBe('More fields are not listed')
  })

  it('writes one fact per field', () => {
    expect(
      fieldOriginFacts([
        {
          field: 'text',
          truncated: false,
          sources: [{ kind: 'fixed' }, { kind: 'run_input', path: ['topic'] }],
        },
      ]),
    ).toEqual([{ label: 'Text', value: 'fixed in the workflow; from the run input (topic)' }])
  })

  it('says a declared field left empty is not sent, without its declared sources', () => {
    expect(
      fieldOriginFacts([
        { field: 'description', sent: false, truncated: false, sources: [{ kind: 'fixed' }] },
      ]),
    ).toEqual([{ label: 'Description', value: 'Not sent: it was left empty' }])
  })
})

describe.each([
  [{ form: { fields: [] } }, 'Starts when someone fills in its form'],
  [{ webhook: true }, 'Starts when its webhook is called'],
  [{ manual: true }, 'Starts when someone runs it'],
])('triggerText %j', (trigger, expected) => {
  it('names how the workflow starts', () => {
    expect(triggerText({ trigger } as never)).toBe(expected)
  })
})

describe.each([
  ['every 15m', 'every 15 minutes (counted from activation)'],
  ['every 1h', 'every hour (counted from activation)'],
  ['every 3h', 'every 3 hours (counted from activation)'],
  ['every 24h', 'every day (counted from activation)'],
  ['every 168h', 'every week (counted from activation)'],
  ['every 1m', 'every 1m'],
  ['every 14m', 'every 14m'],
  ['every 1 H', 'every 1 H'],
  ['every  3h', 'every  3h'],
  ['every 8784h', 'every 8784 hours (counted from activation)'],
  ['every 8785h', 'every 8785h'],
  ['CRON 0 7 * * 1', 'CRON 0 7 * * 1'],
  ['cron  0 7 * * 1', 'cron  0 7 * * 1'],
  ['cron 0 7 30 * *', 'on the schedule 0 7 30 * * (UTC)'],
  ['cron */60 * * * *', 'every hour'],
  ['cron */1 * * * *', 'every minute'],
  ['cron 0 7 * * *', `every day at ${clockWords('07:00')}, UTC`],
  ['cron 30 9 * * 1', `Mondays at ${clockWords('09:30')}, UTC`],
  ['cron 0 0 * * 0', `Sundays at ${clockWords('00:00')}, UTC`],
  ['cron 0 8 * * 1-5', `weekdays at ${clockWords('08:00')}, UTC`],
  ['cron 0 6 15 * *', `monthly on the 15th at ${clockWords('06:00')}, UTC`],
  ['cron 00 7 * * *', 'every day at 07:00 UTC'],
  ['cron */15 * * * *', 'every 15 minutes'],
  ['cron 0,15,30,45 * * * *', 'every 15 minutes'],
  ['cron 5,35 * * * *', 'every 30 minutes from minute 5'],
  ['cron 0,20,45 * * * *', 'on the schedule 0,20,45 * * * * (UTC)'],
  ['cron 0 */2 * * *', 'every 2 hours'],
  ['cron 30 */6 * * *', 'every 6 hours at minute 30'],
  ['cron 20 * * * *', 'every hour at minute 20'],
  ['cron */40 * * * *', 'on the schedule */40 * * * * (UTC)'],
  ['cron */0 * * * *', 'on the schedule */0 * * * * (UTC)'],
  ['cron 0 7 * * 7', 'on the schedule 0 7 * * 7 (UTC)'],
  ['cron 0 7 * * MON', 'on the schedule 0 7 * * MON (UTC)'],
  ['cron 0 7 * * 1,3', `Mondays and Wednesdays at ${clockWords('07:00')}, UTC`],
  ['cron 0 7 * * 3,1', 'on the schedule 0 7 * * 3,1 (UTC)'],
  ['cron 60 7 * * *', 'on the schedule 60 7 * * * (UTC)'],
  ['cron 0 24 * * *', 'on the schedule 0 24 * * * (UTC)'],
  ['cron 0 7 29 * *', 'on the schedule 0 7 29 * * (UTC)'],
  ['cron 0 7 31 * *', 'on the schedule 0 7 31 * * (UTC)'],
  ['cron 0 7 1 * 1', 'on the schedule 0 7 1 * 1 (UTC)'],
  ['cron 0 7 * 6 *', 'on the schedule 0 7 * 6 * (UTC)'],
  ['cron 0 7 * *', 'cron 0 7 * *'],
  ['after 5m', '5 minutes after the previous run finished'],
  ['after 1h', '1 hour after the previous run finished'],
])('scheduleText %s', (schedule, expected) => {
  it('says the schedule in words or keeps it raw', () => {
    expect(scheduleText(schedule)).toBe(expected)
  })
})

describe('triggerText for schedules', () => {
  it('starts the line with Runs', () => {
    expect(triggerText({ trigger: { schedule: 'cron 0 7 * * 1' } } as never)).toBe(
      `Runs Mondays at ${clockWords('07:00')}, UTC`,
    )
    expect(
      triggerText({
        trigger: { schedule: 'cron 0 7 * * 1-5', timezone: 'America/New_York' },
      } as never),
    ).toBe(`Runs weekdays at ${clockWords('07:00')}, America/New York time`)
    expect(triggerText({ trigger: { schedule: 'every 15m' } } as never)).toBe(
      'Runs every 15 minutes (counted from activation)',
    )
  })

  it('names the target version schedule and its steps in the activation headline', () => {
    const target = { trigger: { schedule: 'cron 0 7 * * 1' }, do: [{ brief: { agent: 'a' } }] }
    expect(activationHeadline({ returning: false, instance: false, target })).toBe(
      `This version will run with your rights: 1 step, Mondays at ${clockWords('07:00')} (UTC) and when you press Run now. A later version has to be activated again.`,
    )
  })
})

describe('activationHeadline', () => {
  it('counts nested steps and says how the version starts', () => {
    expect(activationHeadline({ returning: false, instance: false, target: DEFINITION_V2 })).toBe(
      'This version will run with your rights: 4 steps, every 3 hours (counted from activation) and when you press Run now. A later version has to be activated again.',
    )
  })

  it('names the form start, the instance limit and a return without the later-version line', () => {
    const target = { trigger: { form: {} }, do: [{ ask: { human: 'x' } }] }
    expect(activationHeadline({ returning: true, instance: true, target })).toBe(
      'Newer versions stay saved. This earlier version will run as Agnes: 1 step, when someone fills in its form. It may only start its granted job.',
    )
    expect(activationHeadline({ returning: false, instance: false, target: undefined })).toBe(
      'This version will run with your rights. A later version has to be activated again.',
    )
  })
})

describe.each([
  [{ name: 'post_to_linear', change: 'added' }, 'New step: Post to Linear'],
  [{ name: 'notify-slack', change: 'removed' }, 'Removed step: Notify Slack'],
  [{ name: 'file_jira_ticket', change: 'changed' }, 'Changed step: File Jira ticket'],
  [{ name: 'x', change: 'moved' }, 'X: moved'],
  [{ name: 'send_gmail', change: 'added' }, 'New step: Send Gmail'],
])('stepChangeText %j', (item, expected) => {
  it('says what happened to the step in plain words', () => {
    expect(stepChangeText(item)).toBe(expected)
  })
})

describe('stepChangeText with titles', () => {
  it('names the step by its title', () => {
    const titles = new Map([['ap_match', 'AP match: catch invoice errors']])
    expect(stepChangeText({ name: 'ap_match', change: 'added' }, titles)).toBe(
      'New step: AP match: catch invoice errors',
    )
    expect(stepChangeText({ name: 'brief', change: 'changed' }, titles)).toBe('Changed step: Brief')
  })
})

describe('otherChangesText', () => {
  it('names the settings as the page does', () => {
    expect(otherChangesText(['trigger', 'max_budget'])).toBe(
      'Other settings changed: Start, Max budget',
    )
  })
})

const SCHEDULED = { trigger: { schedule: 'every 3h' } }
const HOOKED = { trigger: { webhook: true } }
const MANUAL = { trigger: { manual: true } }

describe.each([
  ['nothing active, schedule', null, SCHEDULED, null, [], [/Runs of version/, /Scheduled runs/]],
  [
    'nothing active, webhook',
    null,
    HOOKED,
    null,
    [/webhook is turned on in Settings/],
    [/Runs of version/],
  ],
  ['nothing active, form', null, { trigger: { form: {} } }, null, [], [/./]],
  [
    'active webhook to scheduled',
    2,
    SCHEDULED,
    HOOKED,
    [/webhook will no longer start/],
    [/schedule of version/, /Scheduled runs/],
  ],
  [
    'active schedule to manual',
    2,
    MANUAL,
    SCHEDULED,
    [/schedule of version 2 will no longer/],
    [/webhook/, /Scheduled runs \(/],
  ],
  [
    'active schedule kept',
    2,
    SCHEDULED,
    SCHEDULED,
    [],
    [/Runs of version/, /no longer start/, /Scheduled runs/],
  ],
])('activationConsequences: %s', (_name, active, target, was, present, absent) => {
  it('lists only what applies', () => {
    const lines = activationConsequences(active, target, was)
    for (const pattern of present) expect(lines.some((line) => pattern.test(line))).toBe(true)
    for (const pattern of absent) expect(lines.some((line) => pattern.test(line))).toBe(false)
  })
})

describe('consentStatus', () => {
  const consent = (patch: Partial<WorkflowConsent>) =>
    ({ revoked_at: null, live: true, reactivation_required: false, ...patch }) as WorkflowConsent
  it('treats a given consent as settled and keeps a withdrawn or expired one marked', () => {
    expect(SETTLED_TONES.has(consentStatus(consent({})).tone)).toBe(true)
    expect(SETTLED_TONES.has(consentStatus(consent({ revoked_at: '2026-11-01' })).tone)).toBe(false)
    expect(SETTLED_TONES.has(consentStatus(consent({ live: false })).tone)).toBe(false)
  })
})

describe('openRunsWarning', () => {
  type Impact = NonNullable<Parameters<typeof openRunsWarning>[0]>
  const run = (id: string, patch: Partial<Impact['runs'][number]>): Impact['runs'][number] => ({
    id,
    mode: 'live',
    state: 'running',
    trigger_kind: 'manual',
    initiator_name: 'Dana',
    initiator_user_id: 'u1',
    created_at: '2026-12-05T09:00:00Z',
    unsettled: false,
    nested: false,
    calling_workflow: null,
    waits_for: [],
    ...patch,
  })
  const impact = (runs: Impact['runs']): Impact => ({
    activation_id: 'a1',
    version_number: 3,
    capped: false,
    runs,
  })
  it('says nothing without open runs', () => {
    expect(openRunsWarning(undefined, 'wf')).toBeNull()
    expect(openRunsWarning(impact([]), 'wf')).toBeNull()
  })
  it('names each kind of run and keeps unsettled runs out of the ending count', () => {
    const warning = openRunsWarning(
      impact([
        run('a', { waits_for: [{ kind: 'question', who: 'person', name: 'Ana', you: false }] }),
        run('b', {
          mode: 'test',
          waits_for: [{ kind: 'question', who: 'person', name: 'Dana', you: true }],
        }),
        run('c', { nested: true, calling_workflow: { id: 'wf2', title: 'Monthly close' } }),
        run('d', { nested: true, calling_workflow: null }),
        run('e', { unsettled: true, state: 'outcome_unknown' }),
      ]),
      'wf',
    )
    const ending = warning?.willEnd
    expect(ending?.items.map((item) => item.id)).toEqual(['c', 'd', 'a', 'b'])
    expect(ending?.heading).toContain('4')
    expect(ending?.items[0]?.title).toContain('Monthly close')
    expect(ending?.items[0]?.href).toContain('/workflows/wf2')
    expect(ending?.items[2]?.detail).toContain('Ana')
    expect(ending?.items[3]?.title).toContain('Test run')
    expect(ending?.items[3]?.detail).toContain('your')
    expect(warning?.staysOpen?.items.map((item) => item.id)).toEqual(['e'])
    expect(warning?.staysOpen?.items[0]?.tone).toBe('neutral')
  })
  it('lists every calling run first and counts only the own runs in the overflow row', () => {
    const own = ['a', 'b', 'c', 'd', 'e'].map((id) => run(id, {}))
    const calling = [run('x', { nested: true, calling_workflow: { id: 'wf2', title: 'Close' } })]
    const warning = openRunsWarning(impact([...own, ...calling]), 'wf')
    const ids = warning?.willEnd?.items.map((item) => item.id)
    expect(ids).toEqual(['x', 'a', 'b', 'c', 'rest'])
    expect(warning?.willEnd?.items[4]?.href).toContain('/workflows/wf?tab=runs')
  })
  it('does not link a nested run whose calling workflow the viewer may not open', () => {
    const warning = openRunsWarning(impact([run('d', { nested: true })]), 'wf')
    expect(warning?.willEnd?.items[0]?.href).toBeNull()
    expect(warning?.willEnd?.items[0]?.title).toContain('another workflow')
    expect(warning?.staysOpen).toBeNull()
  })
})

describe('a step that runs an app job', () => {
  it('is named by the job and the app, not by its id', () => {
    const definition = {
      workflow: 'w',
      trigger: { manual: {} },
      do: [{ run_job: { call: 'app.run_job', input: { app: 'demo', job: 'sync' } } }],
    } as unknown as Definition
    expect(stepTitles(definition, new Map([['demo', 'Workflow demo sync']])).get('run_job')).toBe(
      'Runs sync of Workflow demo sync',
    )
  })
})
