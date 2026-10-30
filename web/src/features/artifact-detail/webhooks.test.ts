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
    expect(() => webhookBody(emptyWebhookForm())).toThrow()
    const none = { version: false, comment: false, read: false, expiry: false }
    expect(() => webhookBody({ ...emptyWebhookForm(), url: 'https://x', events: none })).toThrow()
    expect(() =>
      webhookBody({ ...emptyWebhookForm(), url: 'https://x', headerName: 'Authorization' }),
    ).toThrow()
  })
})

describe('failureText', () => {
  it('names consecutive failures only when there are some', () => {
    expect(failureText({ id: 'w', failures: 0 })).toBeNull()
    expect(failureText({ id: 'w', failures: 1 })).not.toBeNull()
    expect(failureText({ id: 'w', failures: 3 })).not.toEqual(failureText({ id: 'w', failures: 1 }))
  })
})
