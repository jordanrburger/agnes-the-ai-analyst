import { describe, expect, it } from 'vitest'
import { splitAskContext } from '../chat/askContextBlock'
import { withAskContext } from '../../patterns/askContext'
import { appAskContext, askAvailability, askTabId } from './askModel'

const settingsHref = '/apps/detail/sales'

describe('appAskContext', () => {
  it('names the app alone on its root tab', () => {
    expect(appAskContext('sales', 'Sales', { id: '_root', label: 'Sales' })).toEqual({
      kind: 'data_app',
      id: 'sales',
      label: 'Sales',
    })
    expect(askTabId({ id: '_root', label: 'Sales' })).toBeNull()
  })

  it('carries the declared tab and survives the question line round trip', () => {
    const context = appAskContext('sales', 'Sales', { id: 'pipeline', label: 'Pipeline' })
    expect(context.id).toBe('sales/pipeline')
    const split = splitAskContext(withAskContext('Why is it down?', context))
    expect(split?.context).toEqual(context)
    expect(split?.question).toBe('Why is it down?')
  })
})

describe('askAvailability', () => {
  const off = { accessFailed: false, settingsHref }

  it('is enabled only when agent access is ready', () => {
    expect(askAvailability({ ...off, accessStatus: 'ready' })).toEqual({ enabled: true })
  })

  it('says why and where to fix it for every other state', () => {
    for (const status of ['off', 'needs_description', 'needs_sync']) {
      const result = askAvailability({ ...off, accessStatus: status })
      expect(result.enabled).toBe(false)
      if (!result.enabled) {
        expect(result.reason.length).toBeGreaterThan(10)
        expect(result.link?.href).toBe(settingsHref)
      }
    }
    expect(askAvailability({ ...off, accessStatus: 'off' })).toMatchObject({
      reason: 'Allow agents to read this app in the app settings first.',
    })
  })

  it('does not point at the settings while the state is unknown or failed', () => {
    expect(askAvailability({ ...off, accessStatus: undefined })).toMatchObject({
      enabled: false,
      link: null,
    })
    expect(
      askAvailability({ accessFailed: true, accessStatus: undefined, settingsHref }),
    ).toMatchObject({
      enabled: false,
      link: null,
    })
  })
})
