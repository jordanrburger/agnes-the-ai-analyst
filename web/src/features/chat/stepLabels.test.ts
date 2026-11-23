import { describe, expect, it } from 'vitest'
import { stepLabels } from './stepLabels'

describe('step labels', () => {
  it('names the data a query looks at in words', () => {
    expect(stepLabels('mcp__agnes__query', { sql: 'SELECT * FROM web_sessions' })).toEqual({
      present: 'Looking up web sessions',
      past: 'Looked up web sessions',
    })
    expect(stepLabels('Bash', { command: 'agnes query "SELECT 1 FROM fct_orders"' }).past).toBe(
      'Looked up orders',
    )
    expect(stepLabels('mcp__agnes__query', {}).past).toBe('Looked up data')
  })

  it('describes the catalog and knowledge steps by what they do for the person', () => {
    expect(stepLabels('mcp__agnes__catalog', {}).present).toBe('Checking which data is available')
    expect(stepLabels('Bash', { command: 'agnes catalog --json' }).past).toBe(
      'Checked which data is available',
    )
    expect(stepLabels('mcp__agnes__graph_search', {})).toEqual({
      present: 'Looking through company knowledge',
      past: 'Looked through company knowledge',
    })
    expect(stepLabels('mcp__agnes__server_info', {}).past).toBe('Checked that Agnes is ready')
  })

  it('reads an unknown tool name as a verb and a subject instead of Using', () => {
    expect(stepLabels('mcp__agnes__linear_search_issues', {})).toEqual({
      present: 'Searching Linear issues',
      past: 'Searched Linear issues',
    })
    expect(stepLabels('mcp__agnes__crm_get_account_context', {}).past).toBe(
      'Read CRM account context',
    )
    expect(stepLabels('mcp__agnes__img_describe', {}).present).toBe('Using Img describe')
    expect(stepLabels('mcp__agnes__linear_list_issues', {}).past).toBe('Listed Linear issues')
    expect(stepLabels('mcp__agnes__delete_event', {}).present).toBe('Deleting event')
    expect(stepLabels('mcp__x__kbc_demo_69dc_get_buckets', {}).present).toBe(
      'Using Kbc demo 69dc get buckets',
    )
  })

  it('names the Agnes tools people see most', () => {
    expect(stepLabels('mcp__agnes__validate_semantic_query', {}).present).toBe(
      'Checking the query against definitions',
    )
    expect(stepLabels('mcp__agnes__certified_query_get', {}).past).toBe('Read a certified query')
    expect(stepLabels('mcp__agnes__get_me', {}).past).toBe('Checked your profile')
    expect(stepLabels('mcp__agnes__wallet_status', {})).toEqual({
      present: 'Checking the spending budget',
      past: 'Checked the spending budget',
    })
    expect(stepLabels('mcp__agnes__glossary_search', {}).present).toBe(
      "Checking your organization's glossary",
    )
  })

  it('keeps the table name when a query is piped into a viewer', () => {
    expect(
      stepLabels('Bash', { command: 'agnes query "SELECT * FROM hubspot_deals" | head -20' }).past,
    ).toBe('Looked up HubSpot deals')
  })
})
