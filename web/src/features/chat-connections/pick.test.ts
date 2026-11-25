import { describe, expect, it } from 'vitest'
import type { ConnectionOffer } from './api'
import { offerTarget, offersMatching, unlistedService } from './pick'

const offer = (name: string, over: Partial<ConnectionOffer> = {}): ConnectionOffer => ({
  source_id: name.toLowerCase(),
  name,
  state: 'connected',
  sign_in: 'none',
  attached: false,
  ...over,
})

const offers = [offer('Slack'), offer('Gmail', { state: 'no_access' }), offer('Google Drive')]

describe('connection picker', () => {
  it('leads a registered service to its source and an unknown name to the service lookup', () => {
    expect(offersMatching(offers, 'gma').map(offerTarget)).toEqual([{ sourceId: 'gmail' }])
    expect(unlistedService(offers, 'gma')).toBeNull()
    expect(unlistedService(offers, '  Salesforce ')).toBe('Salesforce')
    expect(unlistedService(offers, 'google calendar')).toBe('google calendar')
    expect(unlistedService(offers, ' ')).toBeNull()
    expect(offersMatching(offers, 'Slack bot').map(offerTarget)).toEqual([{ sourceId: 'slack' }])
    expect(unlistedService(offers, 'Slack bot')).toBeNull()
  })
})
