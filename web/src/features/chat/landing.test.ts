import { describe, expect, it } from 'vitest'
import { greeting } from './greeting'
import type { AgentReachBlock, Landing } from './landingApi'
import { resolveBlanks } from './placeholders'
import { connectionIssuesLine, reachLine } from './reachLine'
import { landingSource, starterRow } from './starters'
import { trustLine } from './trustLine'

const block = (over: Partial<AgentReachBlock> = {}): AgentReachBlock => ({
  reach: [],
  skills: [],
  starters: [],
  blocked: 0,
  reach_more: 0,
  skills_more: 0,
  scoped: false,
  state: 'ready',
  connection_issues: [],
  ...over,
})

const landing = (over: Partial<Landing> = {}): Landing => ({
  admin_notice: null,
  admin_setup: null,
  connect_options: [],
  home_returning: false,
  home_offer_tools: false,
  home_no_reach: false,
  chat_capabilities: { tables_total: 5, is_admin: false },
  chat_agent_reach: { __default__: block() },
  landing_role: 'user',
  landing_state: 'first',
  ...over,
})

describe('resolveBlanks', () => {
  it('strips every blank and records where each one sits', () => {
    expect(resolveBlanks('Compare {{metric}} in {{ period }}')).toEqual({
      text: 'Compare metric in period',
      spans: [
        [8, 14],
        [18, 24],
      ],
    })
  })

  it('leaves a question without blanks, an empty blank or broken braces alone', () => {
    expect(resolveBlanks('How many?')).toBeNull()
    expect(resolveBlanks('Show {{   }}')).toBeNull()
    expect(resolveBlanks(`{{${' '.repeat(5000)}`)).toBeNull()
  })
})

describe('greeting', () => {
  it('follows the browser clock and the first name', () => {
    expect(greeting(9, 'Dana Novak')).toEqual({ text: 'Good morning, Dana', night: false })
    expect(greeting(19, undefined)).toEqual({ text: 'Good evening', night: true })
  })
})

describe('reachLine', () => {
  const caps = { tables_total: 5, is_admin: true }

  it('says everything for an unscoped block and marks an unreadable source for admins', () => {
    const line = reachLine(
      block({
        reach: [{ kind: 'data_package', name: 'CRM', status: 'source_unreadable' }],
        blocked: 1,
      }),
      caps,
      'Agnes',
    )
    expect(line).toEqual({
      kind: 'chips',
      lead: 'Everything you can reach',
      items: [],
      more: 0,
      marks: ["Agnes can't sign in to CRM right now"],
    })
  })

  it('names the ready data of a scoped agent with its remainder', () => {
    const line = reachLine(
      block({
        scoped: true,
        reach: [
          { kind: 'data_package', name: 'Sales', status: 'ready' },
          { kind: 'data_package', name: 'HR', status: 'not_granted' },
        ],
        reach_more: 2,
      }),
      caps,
      'Agnes',
    )
    expect(line).toEqual({
      kind: 'chips',
      lead: null,
      items: [{ kind: 'data', name: 'Sales' }],
      more: 2,
      marks: ['HR no longer shared with you'],
    })
  })

  it('explains an empty state with its fix', () => {
    expect(reachLine(block({ scoped: true, state: 'scope_opaque' }), caps, 'Agnes')).toEqual({
      kind: 'note',
      text: 'Narrowed to specific tables.',
      link: { href: '/agents', label: 'See its data' },
    })
    expect(
      reachLine(block({ scoped: true, state: 'all_blocked' }), { ...caps, is_admin: false }, 'A'),
    ).toEqual({
      kind: 'note',
      text: "Its data isn't available right now. Ask your admin to check the source.",
      link: null,
    })
  })

  it('prefers expired sign-ins over missing connections', () => {
    expect(
      connectionIssuesLine([
        { name: 'Slack', state: 'not_connected', href: '/a' },
        { name: 'Jira', state: 'expired', href: '/b' },
      ]),
    ).toEqual({
      kind: 'note',
      text: 'Jira sign-in expired',
      link: { href: '/b', label: 'Reconnect' },
    })
  })
})

describe('connectionIssuesLine sign-in wording', () => {
  it('says the connection is missing for the reader, not for the organization', () => {
    expect(connectionIssuesLine([{ name: 'Slack', state: 'not_connected', href: '/a' }])).toEqual({
      kind: 'note',
      text: 'Slack isn’t connected for you',
      link: { href: '/a', label: 'Connect' },
    })
  })

  it('agrees with more than one connection', () => {
    const line = connectionIssuesLine([
      { name: 'Slack', state: 'not_connected', href: '/a' },
      { name: 'Google', state: 'not_connected', href: '/b' },
    ])
    expect(line).toMatchObject({ kind: 'note', text: 'Slack and Google aren’t connected for you' })
  })
})

describe('starterRow', () => {
  it('offers the product questions when the reader can reach nothing', () => {
    const row = starterRow(
      landing({ chat_capabilities: { tables_total: 0, is_admin: true } }),
      null,
      'Agnes',
    )
    expect(row.starters.map((s) => s.label)).toEqual([
      'How do I connect our data?',
      'What will people be able to ask?',
    ])
  })

  it('resolves blanks and names the source unless the question already does', () => {
    const source = block({
      starters: [
        { text: 'Revenue in {{quarter}}?', source: { kind: 'data_package', name: 'Finance' } },
        { text: 'How is Finance doing?', source: { kind: 'data_package', name: 'Finance' } },
      ],
    })
    const row = starterRow(landing(), source, 'Agnes')
    expect(row.starters.map(({ label, reason, blank }) => ({ label, reason, blank }))).toEqual([
      { label: 'Revenue in quarter?', reason: 'from Finance', blank: [11, 18] },
      { label: 'How is Finance doing?', reason: '', blank: null },
    ])
  })

  it('says why an authored-less scope has no questions', () => {
    expect(starterRow(landing(), block({ state: 'unauthored' }), 'Agnes').note).toBe(
      'No suggested questions for this data.',
    )
  })

  it('lets an unscoped agent inherit the reader’s own block and a shared agent none', () => {
    const data = landing({
      chat_agent_reach: { __default__: block(), sales: block({ scoped: false }) },
    })
    expect(landingSource(data, { slug: 'sales', mine: true }).source).toBe(
      data.chat_agent_reach.__default__,
    )
    expect(landingSource(data, { slug: 'x', mine: false })).toEqual({
      own: null,
      source: null,
      shared: true,
    })
  })
})

describe('trustLine', () => {
  const agent = { id: 'a1', mine: false, owner_name: 'Dana' }

  it('says whose access a shared agent answers with', () => {
    expect(
      trustLine(agent, {
        agent_id: 'a1',
        acts_as_owner: [],
        acts_as_owner_hidden: 0,
        missing: 0,
        areas: [{ area: 'data', open_ended: true, items: [], hidden: [], hidden_count: 0 }],
      }),
    ).toBe('Answers with your access: anything you and Dana can both reach.')
  })

  it('says a shared agent is paused when its owner left, and nothing for your own', () => {
    expect(trustLine({ ...agent, ownership: { owner_active: false } }, undefined)).toBe(
      'Paused because Dana left. An admin can transfer it to someone or delete it.',
    )
    expect(trustLine({ id: 'b', mine: true }, undefined)).toBeNull()
  })
})
