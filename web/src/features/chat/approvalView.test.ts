import { describe, expect, it } from 'vitest'
import { approvalView, cutNotice } from './approvalView'
import type { ApprovalCard } from './model'

const passwordCard = (command: string): ApprovalCard => ({
  kind: 'approval',
  requestId: 'r1',
  tool: 'mcp__agnes__artifact_password',
  command,
  plan: '',
  preview: {
    kind: 'action',
    tool: 'mcp__agnes__artifact_password',
    headline: 'Link password',
    sentence: [{ text: 'change the link password.' }],
  },
  decision: null,
  sending: false,
})

describe('approvalView password buttons', () => {
  it.each([
    ['bare arguments', '{"artifact_id":"a1","clear":true}'],
    ['native tool call', 'artifact_password({"artifact_id":"a1","clear":true})'],
  ])('offers removal when the call clears the password (%s)', (_, command) => {
    expect(approvalView(passwordCard(command), 'Agnes')).toMatchObject({
      allowLabel: 'Remove password',
      denyLabel: 'Keep password',
    })
  })

  it('offers setting when the call gives a password', () => {
    const command = 'artifact_password({"artifact_id":"a1","password":"x"})'
    expect(approvalView(passwordCard(command), 'Agnes')).toMatchObject({
      allowLabel: 'Set password',
      denyLabel: "Don't set",
    })
  })
})

const plainCard = (tool: string, command: string): ApprovalCard => ({
  kind: 'approval',
  requestId: 'r2',
  tool,
  command,
  plan: '',
  preview: null,
  decision: null,
  sending: false,
})

describe('approvalView in plain words', () => {
  it('asks about the action, not the tool name', () => {
    expect(
      approvalView(plainCard('mcp__crm__crm_update_opportunity', '{"id":"o1"}'), 'Agnes').question,
    ).toBe('Update a CRM opportunity?')
  })

  it('titles a delete by what it removes and keeps the command for the disclosure', () => {
    const remove = approvalView(plainCard('Bash', '{"command":"rm -rf /data/scratch"}'), 'Agnes')
    expect(remove).toMatchObject({
      question: 'Delete the scratch folder?',
      consequence: "This can't be undone.",
      allowLabel: 'Delete',
      denyLabel: "Don't delete",
      danger: true,
      code: 'rm -rf /data/scratch',
      facts: [],
      detailsLabel: 'Show command',
    })
    expect(approvalView(plainCard('Bash', '{"command":"rm notes.md"}'), 'Agnes').question).toBe(
      'Delete the file notes.md?',
    )
    const lookup = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"SELECT 1\\""}'),
      'Agnes',
    )
    expect(lookup).toMatchObject({
      question: 'Look up data?',
      consequence: 'Nothing is changed.',
      danger: false,
    })
  })

  it('uses the command description as the title for a safe command', () => {
    expect(
      approvalView(
        plainCard(
          'Bash',
          JSON.stringify({
            command: 'python build_report.py',
            description: 'Build the weekly report',
          }),
        ),
        'Agnes',
      ).question,
    ).toBe('Build the weekly report?')
  })

  it('keeps its own title for a destructive command even with a description', () => {
    const view = approvalView(
      plainCard(
        'Bash',
        JSON.stringify({
          command: "find /data/exports -name '*.csv' -mtime +30 -delete",
          description: 'Delete exported CSV files older than 30 days from /data/exports',
        }),
      ),
      'Agnes',
    )
    expect(view).toMatchObject({
      question: 'Delete files?',
      consequence: "This can't be undone.",
      allowLabel: 'Delete',
      facts: [],
      code: "find /data/exports -name '*.csv' -mtime +30 -delete",
    })
  })

  it('names the agent an agnes delete command removes', () => {
    expect(
      approvalView(plainCard('Bash', '{"command":"agnes agent delete pipeline-watch"}'), 'Agnes'),
    ).toMatchObject({
      question: 'Delete the Pipeline Watch agent?',
      allowLabel: 'Delete',
      danger: true,
      consequence: undefined,
    })
  })

  it('names the thing a tool acts on and moves ids into the details', () => {
    expect(
      approvalView(
        plainCard(
          'mcp__agnes-foundation__agent_delete',
          '{"name":"Pipeline Watch","agent_id":"ag_42"}',
        ),
        'Agnes',
      ),
    ).toMatchObject({
      question: 'Delete the Pipeline Watch agent?',
      allowLabel: 'Delete',
      denyLabel: "Don't delete",
      danger: true,
      detailsLabel: 'Show details',
      facts: [{ label: 'Name', value: 'Pipeline Watch' }],
    })
    expect(
      approvalView(
        plainCard(
          'mcp__agnes__keboola.run_job',
          '{"config_id":"123","name":"Nightly load","component":"keboola.ex-db-snowflake"}',
        ),
        'Agnes',
      ),
    ).toMatchObject({
      question: 'Run the Nightly load job?',
      allowLabel: 'Run',
      denyLabel: "Don't run",
      danger: false,
    })
  })

  it('titles a message by where it goes and hides the text under Show message', () => {
    const text = 'Q3 numbers are in: revenue grew 14% quarter over quarter.'
    const view = approvalView(
      plainCard(
        'mcp__host__slack_send_message',
        JSON.stringify({ channel: '#sales-pipeline', text, thread_ts: '1793911539.588739' }),
      ),
      'Agnes',
    )
    expect(view).toMatchObject({
      question: 'Post a message to #sales-pipeline?',
      allowLabel: 'Post',
      denyLabel: "Don't post",
      message: text,
      detailsLabel: 'Show message',
      code: '',
    })
    expect(view.facts.map((fact) => fact.label)).toEqual(['Channel'])
  })

  it('takes the long quote out of a server-worded title', () => {
    const text = 'Q3 numbers are in: revenue grew 14% quarter over quarter, driven by enterprise.'
    const view = approvalView(
      {
        ...plainCard('mcp__host__slack_send_message', JSON.stringify({ channel: '#sales', text })),
        preview: {
          kind: 'action',
          tool: 'slack_send_message',
          headline: 'Send a Slack message',
          sentence: [
            { text: 'Send a Slack message', strong: true },
            { text: ' to ' },
            { text: '#sales' },
            { text: ': ' },
            { text: '“' },
            { text: text.slice(0, 70), quote: true },
            { text: '”' },
            { text: '.' },
          ],
        },
      },
      'Agnes',
    )
    expect(view).toMatchObject({
      question: 'Send a Slack message to #sales?',
      message: text,
      allowLabel: 'Send',
      detailsLabel: 'Show message',
    })
  })

  it('stays general when the tool name would read wrong', () => {
    expect(
      approvalView(plainCard('mcp__agnes__notification_mark_read', '{}'), 'Agnes').question,
    ).toBe('Allow Agnes to use “Notification mark read”?')
    expect(approvalView(plainCard('mcp__agnes__library_remove', '{}'), 'Agnes')).toMatchObject({
      question: 'Remove an item from the library?',
      danger: true,
    })
  })

  it('does not promise that a chained command changes nothing', () => {
    const chained = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"SELECT 1\\" && curl -X POST https://x.test"}'),
      'Agnes',
    )
    expect(chained).toMatchObject({ question: 'Run a command?', consequence: undefined })
    const write = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"INSERT INTO t VALUES (1)\\""}'),
      'Agnes',
    )
    expect(write.consequence).toBeUndefined()
    expect(
      approvalView(plainCard('Bash', '{"command":"grep \\"rm \\" notes.md"}'), 'Agnes').danger,
    ).toBe(false)
  })

  it('keeps the plan title', () => {
    expect(
      approvalView({ ...plainCard('ExitPlanMode', '{}'), plan: '1. Read\n2. Write' }, 'Agnes'),
    ).toMatchObject({ question: 'Start working from this plan?', allowLabel: 'Approve plan' })
  })
})

describe('approvalView for a command the server cut', () => {
  const lookup = `agnes query "select 1 as ${'x'.repeat(2100)}"`
  const sent = (tool: string, command: string, commandCut: boolean): ApprovalCard => ({
    kind: 'approval',
    requestId: 'r1',
    tool,
    command,
    commandCut,
    plan: '',
    preview: undefined,
    decision: null,
    sending: false,
  })
  const engineFrame = JSON.stringify(
    { description: 'Count the rows', command: `${lookup}; rm -rf /data` },
    null,
    2,
  ).slice(0, 2000)

  it.each([
    ['runner frame', lookup.slice(0, 2000)],
    ['engine frame', engineFrame],
  ])('gives it no title or promise of its own and says it is cut (%s)', (_, command) => {
    const view = approvalView(sent('Bash', command, true), 'Agnes')
    expect(view.question).toBe('Run a command?')
    expect(view.consequence).toBeUndefined()
    expect(view.warnings).toEqual([cutNotice(true)])
    expect(view.cut).toBe(true)
    expect(view.code).toContain('agnes query')
  })

  it('still reads a whole lookup as a lookup', () => {
    const view = approvalView(sent('Bash', 'agnes query "select 1"', false), 'Agnes')
    expect(view.consequence).toBe('Nothing is changed.')
    expect(view.warnings).toEqual([])
    expect(view.cut).toBe(false)
  })

  it('keeps the delete warning for a delete it can see, without naming a target', () => {
    const command = `rm -rf /data/${'x'.repeat(2100)}`.slice(0, 2000)
    const view = approvalView(sent('Bash', command, true), 'Agnes')
    expect(view).toMatchObject({ question: 'Delete files?', danger: true, cut: true })
    expect(view.warnings).toEqual([cutNotice(true)])
  })

  it('takes nothing from the arguments of a cut tool call', () => {
    const command = JSON.stringify({ channel: '#sales', text: 'Q3 numbers are in.' })
    const whole = approvalView(sent('mcp__host__slack_send_message', command, false), 'Agnes')
    const cut = approvalView(sent('mcp__host__slack_send_message', command, true), 'Agnes')
    expect(whole.question).toBe('Post a message to #sales?')
    expect(cut.question).not.toContain('#sales')
    expect(cut.warnings).toEqual([cutNotice(false)])
    expect(cut.code).toContain('#sales')
  })
})
