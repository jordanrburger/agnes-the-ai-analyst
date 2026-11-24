import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  initialValues,
  materializeMessage,
  READ_ONLY_MARK_NEEDS_POSTGRES,
  readOnlyMarkAction,
  readOnlyMarkError,
  toolAccess,
  saveSummary,
  suggestExposedName,
  toSelection,
  toolRequest,
  validateExposedName,
  validateSchedule,
} from './tools'
import type { MCPMaterializeResult, MCPToolProposal, MCPToolSummary } from './types'

const proposal = (patch: Partial<MCPToolProposal> = {}): MCPToolProposal => ({
  name: 'list_issues',
  suggested_mode: 'materialize',
  description: 'List issues',
  input_schema: { type: 'object' },
  read_only: true,
  ...patch,
})

const registered = (patch: Partial<MCPToolSummary> = {}) =>
  ({
    tool_id: 's1__list_issues',
    original_name: 'list_issues',
    exposed_name: 'linear_list_issues',
    mutating: false,
    ...patch,
  }) as MCPToolSummary

describe('discover tools', () => {
  it('suggests a safe exposed name from the source name', () => {
    expect(suggestExposedName('list-issues', 'Linear Prod')).toBe('linear_prod_list_issues')
    expect(suggestExposedName('x', '9 lives')).toBe('t_9_lives_x')
  })

  it('starts a new proposal at its suggested mode and an already registered one at skip', () => {
    expect(initialValues(proposal(), [], 'Linear')).toEqual({
      mode: 'materialize',
      exposed_name: 'linear_list_issues',
      schedule: '',
    })
    expect(initialValues(proposal(), [registered({ exposed_name: 'kept' })], 'Linear')).toEqual({
      mode: 'skip',
      exposed_name: 'kept',
      schedule: '',
    })
  })

  it('requires a schedule only in materialize mode', () => {
    expect(validateSchedule('', { mode: 'materialize' })).toMatch(/required/)
    expect(validateSchedule('', { mode: 'passthrough' })).toBeUndefined()
  })

  it('refuses unsafe table names and clashing exposed names', () => {
    const proposals = [proposal(), proposal({ name: 'get_issue' })]
    const bad = { mode: 'materialize', exposed_name: '1bad-name' }
    expect(validateExposedName(proposals, [], bad, [bad, { mode: 'skip' }])).toMatch(/ASCII/)
    const a = { mode: 'passthrough', exposed_name: 'same' }
    const b = { mode: 'passthrough', exposed_name: 'same' }
    expect(validateExposedName(proposals, [], a, [a, b])).toMatch(/share one exposed name/)
    const held = [registered({ original_name: 'other', exposed_name: 'same' })]
    expect(validateExposedName(proposals, held, a, [a, { mode: 'skip' }])).toMatch(/share/)
  })

  it('creates a new tool and marks an undeclared passthrough as mutating', () => {
    const selection = toSelection(proposal({ read_only: null }), {
      mode: 'passthrough',
      exposed_name: 'li',
    })
    expect(selection).not.toBeNull()
    const request = toolRequest('s1', selection!, [])
    expect(request).toMatchObject({
      kind: 'create',
      body: { tool_id: 's1__list_issues', exposed_name: 'li', mode: 'passthrough', mutating: true },
    })
  })

  it('updates a registered tool and reports when it tightens to mutating', () => {
    const selection = toSelection(proposal({ read_only: false }), {
      mode: 'passthrough',
      exposed_name: 'li',
    })!
    const request = toolRequest('s1', selection, [registered()])
    expect(request).toMatchObject({
      kind: 'update',
      toolId: 's1__list_issues',
      tightens: true,
      body: { mutating: true, schedule: null },
    })
  })

  it('skips rows left at skip', () => {
    expect(toSelection(proposal(), { mode: 'skip' })).toBeNull()
  })

  it('summarises a save', () => {
    expect(saveSummary({ saved: 2, createdMutating: 0, tightened: 0, failures: [] })).toEqual({
      ok: true,
      message: 'Saved 2 tool(s).',
    })
    const failed = saveSummary({
      saved: 1,
      createdMutating: 1,
      tightened: 0,
      failures: [{ row: 'get_issue', detail: 'conflict' }],
    })
    expect(failed.ok).toBe(false)
    expect(failed.message).toMatch(/^1 tool failed: get_issue — conflict\. 1 new passthrough/)
  })

  it('reports a materialize result', () => {
    const result = (patch: Partial<MCPMaterializeResult>) =>
      ({ tables: [], errors: [], ...patch }) as MCPMaterializeResult
    expect(
      materializeMessage(result({ tables: [{ table: 't', rows: 5, empty_upstream: false }] }))
        .message,
    ).toBe('t: 5 rows materialized')
    expect(
      materializeMessage(result({ errors: [{ tool: 't', code: 'empty_upstream', error: '' }] }))
        .message,
    ).toMatch(/nothing materialized/)
    expect(materializeMessage(result({})).message).toBe('Materialize triggered')
  })
})

describe('read-only mark', () => {
  const passthrough = (patch: Partial<MCPToolSummary>) =>
    registered({ mode: 'passthrough', admin_read_only: false, ...patch })

  it('tells a writing tool, a tool read-only by its server and one an admin marked apart', () => {
    const writes = passthrough({ mutating: true })
    const byServer = passthrough({ mutating: false })
    const byAdmin = passthrough({ mutating: false, admin_read_only: true })
    expect([writes, byServer, byAdmin].map(toolAccess)).toEqual([
      'writes',
      'server-read-only',
      'admin-read-only',
    ])
    expect(toolAccess(registered({ mode: 'materialize' }))).toBeNull()
    expect([writes, byServer, byAdmin].map((t) => readOnlyMarkAction(t, true))).toEqual([
      null,
      'mark',
      'unmark',
    ])
    expect(readOnlyMarkAction(byServer, false)).toBeNull()
  })

  it('explains a refusal from the DuckDB backend and from a writing tool in plain words', () => {
    const duck = new ApiError('raw', 501, [], undefined, undefined, 'requires_postgres_backend')
    expect(readOnlyMarkError(duck)).toBe(READ_ONLY_MARK_NEEDS_POSTGRES)
    const refused = readOnlyMarkError(new ApiError('raw', 409))
    expect(refused).not.toContain('raw')
    expect(refused).not.toBe(readOnlyMarkError(new ApiError('raw', 500)))
  })
})
