import { describe, expect, it } from 'vitest'
import type { ArtifactDetail, ReaderMenuItem } from './api'
import {
  MENU_FIELD,
  chatBody,
  chatValues,
  lifecycleBody,
  lifecycleValues,
  readersBody,
} from './settings'

const artifact = (over: Partial<ArtifactDetail> = {}): ArtifactDetail => ({ id: 'a1', ...over })
const item = (key: string, checked = true): ReaderMenuItem => ({
  key,
  group: 'read',
  group_label: 'Read',
  label: key,
  checked,
})

describe('artifact settings', () => {
  it('sends the expiry only for a final artifact whose date changed', () => {
    const initial = lifecycleValues(artifact({ status: 'final' }), '')
    expect(
      lifecycleBody({ ...initial, expires_at: '2026-12-31' }, initial, false, true).expires_at,
    ).toBe('2026-12-31')
    expect(lifecycleBody(initial, initial, false, true)).not.toHaveProperty('expires_at')
    expect(
      lifecycleBody(
        { ...initial, status: 'draft', expires_at: '2026-12-31' },
        initial,
        false,
        true,
      ),
    ).not.toHaveProperty('expires_at')
  })

  it('refuses a reminder lead time outside 0 to 365 and skips it when enforced', () => {
    const initial = lifecycleValues(artifact(), '')
    expect(() =>
      lifecycleBody({ ...initial, expiry_reminder_days: 400 }, initial, false, true),
    ).toThrow()
    expect(
      lifecycleBody({ ...initial, expiry_reminder_days: 400 }, initial, true, true),
    ).not.toHaveProperty('expiry_reminder_days')
  })

  it('hides the shortcuts that are unticked', () => {
    const items = [item('versions'), item('markdown')]
    expect(
      readersBody(
        {
          presentation: 'menu',
          reader_menu: true,
          [`${MENU_FIELD}versions`]: false,
          [`${MENU_FIELD}markdown`]: true,
        },
        items,
      ).reader_menu_hidden,
    ).toEqual(['versions'])
    expect(
      readersBody({ presentation: 'available', reader_menu: false }, items),
    ).not.toHaveProperty('reader_menu_hidden')
  })

  it('sends only the chat settings that changed', () => {
    const initial = chatValues(artifact({ chat_enabled: true }))
    expect(chatBody({ ...initial, chat_suggested_questions: 'Why?\n\nHow?' }, initial)).toEqual({
      chat_suggested_questions: ['Why?', 'How?'],
    })
  })
})
