import { describe, expect, it } from 'vitest'
import { appNameOf, dataAppsOf } from './dataApp'
import type { MessagePart, ToolPart } from './model'

const tool = (id: string, name: string, result?: ToolPart['result']): ToolPart => ({
  type: 'tool',
  tool: name,
  tool_use_id: id,
  state: result === undefined ? 'input-available' : 'output-available',
  args: {},
  result,
})

describe('appNameOf', () => {
  it('turns a slug into a sentence-case name', () => {
    expect(appNameOf('arr-trends')).toBe('Arr trends')
    expect(appNameOf('sales_dashboard')).toBe('Sales dashboard')
    expect(appNameOf('')).toBe('Data app')
  })
})

describe('dataAppsOf', () => {
  it('folds a refresh and the credentials of one app into one row', () => {
    const parts: MessagePart[] = [
      { type: 'text', text: 'Let me refresh it:' },
      tool('a', 'agnes_data_app_refresh', {
        render: 'data_app_preview_refresh',
        slug: 'arr-trends',
      }),
      tool('b', 'mcp__agnes__agnes_data_app_credentials', {
        render: 'data_app_credentials',
        slug: 'arr-trends',
        url: '/apps/arr-trends/',
        password: null,
      }),
    ]
    expect(dataAppsOf(parts)).toEqual([
      {
        slug: 'arr-trends',
        name: 'Arr trends',
        url: '/apps/arr-trends/',
        password: null,
        status: 'Preview refreshed',
      },
    ])
  })

  it('keeps the password and the preview url', () => {
    const parts: MessagePart[] = [
      tool('a', 'agnes_data_app_preview', {
        render: 'data_app_preview',
        slug: 'churn',
        url: '/apps/churn/',
      }),
      tool('b', 'agnes_data_app_credentials', {
        render: 'data_app_credentials',
        slug: 'churn',
        url: null,
        password: 's3cret',
      }),
    ]
    expect(dataAppsOf(parts)).toEqual([
      {
        slug: 'churn',
        name: 'Churn',
        url: '/apps/churn/',
        password: 's3cret',
        status: 'Preview opened',
      },
    ])
  })

  it('lists each app once, in order', () => {
    const parts: MessagePart[] = [
      tool('a', 'agnes_data_app_preview', { render: 'data_app_preview', slug: 'one', url: null }),
      tool('b', 'agnes_data_app_preview', { render: 'data_app_preview', slug: 'two', url: null }),
      tool('c', 'agnes_data_app_close', { render: 'data_app_preview_close', slug: 'one' }),
    ]
    expect(dataAppsOf(parts).map((app) => [app.slug, app.status])).toEqual([
      ['one', 'Preview closed'],
      ['two', 'Preview opened'],
    ])
  })

  it('ignores pending calls, errors and other tools', () => {
    const parts: MessagePart[] = [
      tool('a', 'agnes_data_app_refresh'),
      tool('b', 'agnes_data_app_refresh', 'App is not running'),
      tool('c', 'Bash', { render: 'data_app_preview', slug: 'x', url: null }),
    ]
    expect(dataAppsOf(parts)).toEqual([])
  })
})
