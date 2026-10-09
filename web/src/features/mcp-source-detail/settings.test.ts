import { describe, expect, it } from 'vitest'
import {
  authOptions,
  parseEnv,
  settingsRequest,
  settingsValues,
  staleAuthMessage,
} from './settings'
import type { MCPSourceDetail } from './types'

const source = {
  id: 's1',
  name: 'CRM',
  transport: 'http',
  url: 'https://crm.example.com/mcp',
  command: null,
  args: [],
  scope: 'per_user',
  connect_hint: 'Use your API token.',
  env: { REGION: 'eu' },
  auth_method: 'bearer',
  auth_secret_env: null,
  enabled: true,
} as unknown as MCPSourceDetail

describe('advanced settings', () => {
  it('round-trips a source through the form', () => {
    expect(settingsRequest(settingsValues(source))).toEqual({
      name: 'CRM',
      transport: 'http',
      auth_method: 'bearer',
      auth_secret_env: null,
      scope: 'per_user',
      connect_hint: 'Use your API token.',
      env: { REGION: 'eu' },
      enabled: true,
      command: null,
      args: null,
      url: 'https://crm.example.com/mcp',
    })
  })

  it('sends command and arguments only for stdio', () => {
    const body = settingsRequest({
      ...settingsValues(source),
      transport: 'stdio',
      command: ' npx ',
      args: 'crm-mcp\n\n --stdio ',
    })
    expect(body).toMatchObject({ command: 'npx', args: ['crm-mcp', '--stdio'], url: null })
  })

  it('shows a source without auth as none and sends null', () => {
    const values = settingsValues({ ...source, auth_method: null })
    expect(values.auth_method).toBe('none')
    expect(settingsRequest(values).auth_method).toBeNull()
  })

  it('skips env lines without a key', () => {
    expect(parseEnv('A=1\n=2\nnoequals\n B = x=y ')).toEqual({ A: '1', B: 'x=y' })
  })

  it('keeps a stored auth method that is no longer offered', () => {
    expect(authOptions('header').at(-1)).toEqual({
      value: 'header',
      label: 'header (no longer supported)',
    })
    expect(authOptions('oauth')).toHaveLength(3)
  })

  it('refuses to save an auth method that is no longer offered', () => {
    const values = settingsValues({ ...source, auth_method: 'header' })
    expect(staleAuthMessage(values)).toMatch(/header is no longer supported/)
    expect(() => settingsRequest(values)).toThrow(/Pick another auth method/)
    expect(staleAuthMessage({ ...values, auth_method: 'bearer' })).toBeNull()
  })
})
