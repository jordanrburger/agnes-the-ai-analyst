import { describe, expect, it } from 'vitest'
import type { SettingsResponse } from './api'
import { legacyTarget } from './model'

const data = {
  areas: [],
  settings: [{ key: 'chat.enabled', section: 'chat', area: 'chat' }],
  cards: [
    { card_id: 'chat-section', area: 'chat', href: '/admin/server-config/chat#card-chat-section' },
    { card_id: 'iw-section', area: 'server', href: '/admin/initial-workspace' },
  ],
} as unknown as SettingsResponse

describe('legacyTarget', () => {
  it('sends an old section link to its area', () => {
    expect(legacyTarget(data, '#cfg-s-chat')).toBe('/admin/server-config/chat')
    expect(legacyTarget(data, '#chat')).toBe('/admin/server-config/chat')
  })

  it('sends an old card link to the card on its area page', () => {
    expect(legacyTarget(data, '#chat-section')).toBe('/admin/server-config/chat#card-chat-section')
  })

  it('sends a card that has its own page there', () => {
    expect(legacyTarget(data, '#iw-section')).toBe('/admin/initial-workspace')
  })

  it('leaves everything else on the overview', () => {
    expect(legacyTarget(data, '')).toBeUndefined()
    expect(legacyTarget(data, '#nothing-here')).toBeUndefined()
  })
})
