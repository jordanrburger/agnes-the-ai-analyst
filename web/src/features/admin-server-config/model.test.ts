import { describe, expect, it } from 'vitest'
import type { SettingsResponse } from './api'
import { legacyTarget, savedMessage, toItems } from './model'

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

describe('the People group lists', () => {
  it.each(['people.unlisted_groups', 'people.hidden_groups'])(
    '%s keeps each stored name as it is and flags one that differs only in case',
    (key) => {
      const [item] = toItems({
        areas: [],
        cards: [],
        settings: [
          {
            key,
            section: 'people',
            area: 'privacy',
            kind: 'list',
            control: 'chips',
            value: ['Secret project', 'okta:00gSales', 'guests'],
            option_labels: {
              'Secret project': ['Secret project', ''],
              'okta:00gSales': ['Sales EMEA', 'Sales EMEA'],
              Guests: ['Guests', ''],
            },
          },
        ],
      } as unknown as SettingsResponse)
      expect(item?.value).toEqual(['Secret project', 'okta:00gSales', 'guests'])
      expect(item?.options?.map((option) => [option.value, option.label])).toEqual([
        ['Secret project', 'Secret project'],
        ['okta:00gSales', 'Sales EMEA'],
        ['Guests', 'Guests'],
        ['guests', 'guests (not recognised)'],
      ])
    },
  )
})

describe('savedMessage', () => {
  it('says only saved when every change is live', () => {
    expect(savedMessage(1, { sections_effect: { email: 'live' }, restart_targets: [] })).toBe(
      'Saved 1 change.',
    )
  })

  it('says Agnes restarts it when Agnes can restart what reads it', () => {
    expect(
      savedMessage(2, {
        sections_effect: { chat: 'restart' },
        restart_targets: ['api', 'gateway'],
      }),
    ).toBe('Saved 2 changes. Some apply after Agnes restarts.')
  })

  it('sends the admin to the server operator when no Agnes restart applies it', () => {
    expect(savedMessage(1, { sections_effect: { telegram: 'restart' }, restart_targets: [] })).toBe(
      'Saved 1 change. It applies only after whoever runs the server restarts it.',
    )
  })
})
