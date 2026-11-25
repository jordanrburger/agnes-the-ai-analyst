import { describe, expect, it } from 'vitest'
import { MASKED } from './secretMask'
import { argsText, errorLine, isFailedResult, notConnectedTarget, resultView } from './toolText'
import type { ToolPart } from './model'
import { progressLine, runLabel } from './steps'
import { stripTrailerFences } from './trailerFences'

describe('tool step text', () => {
  it('masks credentials in arguments, header maps and curl headers', () => {
    const args = argsText({
      headers: { Authorization: 'Bearer abc', Accept: 'json' },
      command: "curl -H 'X-Api-Key: s3cret' https://x",
    })
    expect(args).not.toContain('abc')
    expect(args).not.toContain('s3cret')
    expect(args).toContain(MASKED)
    expect(args).toContain('json')
  })

  it('previews row-shaped results as tables and box-drawn text as console output', () => {
    expect(resultView({ columns: ['week', 'n'], rows: [['W1', 3]] })).toEqual({
      kind: 'table',
      columns: ['week', 'n'],
      rows: [{ week: 'W1', n: 3 }],
    })
    expect(resultView({ data: [{ a: 1 }] }).kind).toBe('table')
    expect(resultView('┌─┐\n│1│\n└─┘').kind).toBe('console')
    const secret = resultView({ columns: ['line'], rows: [['Authorization: Bearer x']] })
    expect(JSON.stringify(secret)).not.toContain('Bearer x')
    expect(resultView('Error: boom', true)).toEqual({ kind: 'error', text: 'Error: boom' })
  })

  it('rewrites a tool error into plain language and spots a missing connection', () => {
    expect(
      errorLine('Error executing tool query: 400 Bad Request — Query error: column x not found'),
    ).toBe("That lookup didn't work.")
    expect(
      errorLine(
        "404: {'error': 'graph_disabled', 'hint': 'Ask an administrator to enable graph.enabled.'}",
      ),
    ).toBe('Company knowledge search is turned off. An admin can turn it on.')
    expect(errorLine('400 Bad Request for http://localhost:8000/api/query')).toBe(
      "That lookup didn't work.",
    )
    expect(
      errorLine(
        '503 Service Unavailable — Search unavailable. (search_unavailable) hint: retry shortly',
      ),
    ).toBe('Document search was unavailable.')
    expect(errorLine('Table with name nope does not exist!')).toBe(
      "Agnes looked for a table that doesn't exist here.",
    )
    expect(errorLine('remote_scan_too_large: the scan would read 9 GiB')).toBe(
      'That question would scan too much data. Try narrowing it.',
    )
    expect(errorLine('Aggregate function SUM not allowed in WHERE clause')).toBe(
      'Aggregate function SUM not allowed in WHERE clause',
    )
    expect(errorLine('Expected 512 columns, got 3')).toBe('Expected 512 columns, got 3')
    expect(errorLine('Column order_date is ambiguous')).toBe('Column order_date is ambiguous')
    expect(errorLine("404: {'error': 'graph_disabled'}", false)).toContain('graph_disabled')
    expect(errorLine('The report is still being generated')).toBe(
      'The report is still being generated',
    )
    const missing =
      "You are not connected to 'Salesforce'. Connect it at /me/connections?source=sf.prod"
    expect(notConnectedTarget(missing)).toEqual({
      label: 'Salesforce',
      sourceId: 'sf.prod',
      href: '/library?view=connections&sel=mcp_source%3Asf.prod',
    })
    expect(isFailedResult(null, missing)).toBe(true)
    expect(isFailedResult(undefined, 'Traceback (most recent call last)')).toBe(true)
    expect(isFailedResult(false, 'Error-free run')).toBe(false)
    expect(
      errorLine(JSON.stringify({ error: 'query_failed', message: 'Column x not found' })),
    ).toContain("That lookup didn't work.")
  })

  it('counts a retry against one failure only', () => {
    const fail = (id: string): ToolPart => ({
      type: 'tool',
      tool: 'query',
      tool_use_id: id,
      state: 'output-error',
      args: {},
    })
    const ok: ToolPart = {
      type: 'tool',
      tool: 'query',
      tool_use_id: 'c',
      state: 'output-available',
      args: {},
    }
    expect(runLabel([fail('a'), fail('b'), ok], false, 0, true)).toBe(
      "3 steps · 1 retried · 1 didn't work",
    )
  })

  it('keeps progress to one line that names the step and never says Ran a command', () => {
    const step = (id: string, tool: string, args: ToolPart['args'], done = true): ToolPart => ({
      type: 'tool',
      tool,
      tool_use_id: id,
      state: done ? 'output-available' : 'input-available',
      args,
    })
    const finished = [
      step('a', 'query', {}),
      step('b', 'query', {}),
      step('c', 'Bash', { command: 'ls && cat x' }),
      step('d', 'catalog', {}),
      step('e', 'WebSearch', { query: 'x' }),
    ]
    const done = progressLine(finished, false, 0, true)
    const broken: ToolPart = { ...step('x', 'artifact_create', {}), state: 'output-error' }
    expect(progressLine([broken], false, 0, true)).not.toContain('Created')
    expect(progressLine([broken], false, 0, true)).toContain("1 didn't work")
    expect(done).not.toContain('Ran a command')
    expect(done).not.toContain('\n')
    expect(progressLine(finished.slice(2, 3), false, 0, true)).not.toContain('Ran a command')
    const working = progressLine(
      [...finished, step('f', 'query', { sql: 'select 1 from sales' }, false)],
      true,
      0,
      true,
    )
    expect(working).toContain('sales')
    expect(working).not.toBe(done)
    expect(
      progressLine([step('g', 'Bash', { command: 'ls | wc' }, false)], true, 0, true),
    ).not.toContain('command')
  })

  it('takes trailer fences out of the visible answer', () => {
    const stripped = stripTrailerFences('Answer.\n\n```next_actions\n- More\n```\n')
    expect(stripped).toContain('Answer.')
    expect(stripped).not.toContain('next_actions')
    expect(stripTrailerFences('Keep ```sources\nopen')).toBe('Keep ```sources\nopen')
  })
})
