import { describe, expect, it } from 'vitest'
import type { ArtifactDetail, ReaderMenuItem } from './api'
import {
  MENU_FIELD,
  artifactStatusFact,
  chatBody,
  chatValues,
  lifecycleBody,
  lifecycleValues,
  readersBody,
} from './settings'

const artifact = (over: Partial<ArtifactDetail> = {}): ArtifactDetail => ({
  id: 'a1',
  content_kind: 'document',
  ...over,
})
const item = (key: string, checked = true): ReaderMenuItem => ({
  key,
  group: 'read',
  group_label: 'Read',
  label: key,
  checked,
})

describe('artifact settings', () => {
  it('states a Status fact only for a word the instance uses, and never Draft for no status', () => {
    const now = Date.parse('2026-06-01T00:00:00Z')
    expect(artifactStatusFact('final', '2026-07-01T00:00:00Z', true, now)).toBe(
      'Final · Ready for use',
    )
    expect(artifactStatusFact('final', '2026-05-01T00:00:00Z', true, now)).toBe(
      'Final · Check validity',
    )
    expect(artifactStatusFact('draft', null, true, now)).toBe('Draft')
    expect(artifactStatusFact(null, null, true, now)).toBeNull()
    expect(artifactStatusFact('final', null, false, now)).toBeNull()
    expect(artifactStatusFact('draft', null, false, now)).toBeNull()
    expect(artifactStatusFact('trashed', null, false, now)).toBe('In trash')
  })

  it('preserves a whole-day validity boundary when reminder settings change', () => {
    const initial = lifecycleValues(
      artifact({ status: 'final', expires_at: '2026-10-26T00:00:00+00:00' }),
      '',
      true,
    )
    expect(initial.expires_at).toBe('2026-10-25')
    expect(
      lifecycleBody({ ...initial, expiry_reminder_days: 7 }, initial, false, true, true).expires_at,
    ).toBeUndefined()
  })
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

  it('changes status only when explicitly edited in the settings panel', () => {
    const initial = lifecycleValues(artifact({ status: 'draft' }), '')
    const reminderEdit = { ...initial, expiry_remind_editors: true }
    expect(lifecycleBody(reminderEdit, initial, false, true, true)).not.toHaveProperty('status')
    expect(lifecycleBody({ ...initial, status: 'final' }, initial, false, true, true).status).toBe(
      'final',
    )
    expect(lifecycleBody(reminderEdit, initial, false, true).status).toBe('draft')
    const final = lifecycleValues(artifact({ status: 'final' }), '')
    const readonlyStatus = { ...final }
    delete readonlyStatus.status
    const updated = lifecycleBody(
      { ...readonlyStatus, expires_at: '2026-12-31' },
      final,
      false,
      true,
      true,
    )
    expect(updated).not.toHaveProperty('status')
    expect(updated.expires_at).toBe('2026-12-31')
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

  it('keeps a stored hidden shortcut that has no control on the form', () => {
    expect(
      readersBody(
        { presentation: 'available', reader_menu: true, [`${MENU_FIELD}versions`]: true },
        [item('versions')],
        ['nearby'],
      ).reader_menu_hidden,
    ).toEqual(['nearby'])
  })

  it('sends only the chat settings that changed', () => {
    const initial = chatValues(artifact({ chat_enabled: true }))
    expect(chatBody({ ...initial, chat_suggested_questions: 'Why?\n\nHow?' }, initial)).toEqual({
      chat_suggested_questions: ['Why?', 'How?'],
    })
  })
})
