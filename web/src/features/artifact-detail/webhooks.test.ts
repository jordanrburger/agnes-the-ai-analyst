import { describe, expect, it } from 'vitest'
import { emptyWebhookForm, failureText, webhookBody } from './webhooks'

describe('webhookBody', () => {
  it('sends the chosen events and no auth header when none is given', () => {
    expect(webhookBody({ ...emptyWebhookForm(), url: ' https://x.test/h ' })).toEqual({
      url: 'https://x.test/h',
      events: ['version', 'comment'],
      auth_header: null,
    })
  })

  it('refuses a missing URL, no events or half an auth header', () => {
    expect(() => webhookBody(emptyWebhookForm())).toThrow("Enter the receiver's URL first.")
    const none = { version: false, comment: false, read: false, expiry: false }
    expect(() => webhookBody({ ...emptyWebhookForm(), url: 'https://x', events: none })).toThrow(
      'Pick at least one event.',
    )
    expect(() =>
      webhookBody({ ...emptyWebhookForm(), url: 'https://x', headerName: 'Authorization' }),
    ).toThrow('Fill in both')
  })
})

describe('failureText', () => {
  it('names consecutive failures only when there are some', () => {
    expect(failureText({ id: 'w', failures: 0 })).toBeNull()
    expect(failureText({ id: 'w', failures: 1 })).toBe('1 failed delivery in a row')
    expect(failureText({ id: 'w', failures: 3 })).toBe('3 failed deliveries in a row')
  })
})
