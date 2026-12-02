import { describe, expect, it } from 'vitest'
import { findPin, limitReason, pinIsActive, pinLabel } from './model'
import type { NavPin } from './types'

const app: NavPin = {
  id: '1',
  kind: 'app',
  app_slug: 'demo',
  app_name: 'Demo',
  tab_id: null,
  tab_label: null,
  href: '/apps/view/demo',
}
const tab: NavPin = {
  id: '2',
  kind: 'app_tab',
  app_slug: 'demo',
  app_name: 'Demo',
  tab_id: 'spend',
  tab_label: 'Spend',
  href: '/apps/view/demo?tab=spend',
}

describe('pinLabel', () => {
  it('is the app name, or the app name and the tab', () => {
    expect(pinLabel(app)).toBe('Demo')
    expect(pinLabel(tab)).toBe('Demo · Spend')
  })
})

describe('findPin', () => {
  it('tells an app pin from a tab pin of the same app', () => {
    expect(findPin([app, tab], { kind: 'app', app_slug: 'demo' })?.id).toBe('1')
    expect(findPin([app, tab], { kind: 'app_tab', app_slug: 'demo', tab_id: 'spend' })?.id).toBe(
      '2',
    )
    expect(findPin([app], { kind: 'app_tab', app_slug: 'demo', tab_id: 'spend' })).toBeUndefined()
  })
})

describe('pinIsActive', () => {
  it('marks the app pin on the app root and the tab pin on its tab only', () => {
    expect(pinIsActive(app, '/apps/view/demo', '')).toBe(true)
    expect(pinIsActive(app, '/apps/view/demo', '?tab=_root')).toBe(true)
    expect(pinIsActive(app, '/apps/view/demo', '?tab=spend')).toBe(false)
    expect(pinIsActive(tab, '/apps/view/demo', '?tab=spend')).toBe(true)
    expect(pinIsActive(tab, '/apps/view/demo', '')).toBe(false)
    expect(pinIsActive(tab, '/apps/view/other', '?tab=spend')).toBe(false)
  })
})

describe('limitReason', () => {
  it('speaks only at the limit', () => {
    expect(limitReason([app], 2)).toBeUndefined()
    expect(limitReason([app, tab], 2)).toBe('You can pin up to 2 items. Unpin one to add another.')
  })
})
