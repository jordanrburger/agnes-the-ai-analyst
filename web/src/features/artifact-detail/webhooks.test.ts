import { describe, expect, it } from 'vitest'
import { WEBHOOK_EVENTS, emptyWebhookForm, failureText, webhookBody } from './webhooks'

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
    const none = {
      version: false,
      comment: false,
      read: false,
      expiry: false,
      final: false,
      engagement: false,
      certification: false,
    }
    expect(() => webhookBody({ ...emptyWebhookForm(), url: 'https://x', events: none })).toThrow()
    expect(() =>
      webhookBody({ ...emptyWebhookForm(), url: 'https://x', headerName: 'Authorization' }),
    ).toThrow()
  })

  it('sends final only after explicit selection with the rollout enabled', () => {
    const form = emptyWebhookForm()
    form.url = 'https://receiver.test/hook'
    expect(webhookBody(form, true).events).toEqual(['version', 'comment'])
    form.events.final = true
    expect(webhookBody(form, true).events).toEqual(['version', 'comment', 'final'])
    expect(() => webhookBody(form, false)).toThrow('Marked as final events are unavailable')
    expect(form.events.final).toBe(true)
  })
})

describe('failureText', () => {
  it('names consecutive failures only when there are some', () => {
    expect(failureText({ id: 'w', failures: 0 })).toBeNull()
    expect(failureText({ id: 'w', failures: 1 })).not.toBeNull()
    expect(failureText({ id: 'w', failures: 3 })).not.toEqual(failureText({ id: 'w', failures: 1 }))
  })
})

describe('the certification event', () => {
  it('says it fires when a query is certified again', () => {
    expect(WEBHOOK_EVENTS.find((event) => event.value === 'certification')).toMatchObject({
      title: 'Certified query certified again',
      description: 'Fires when a certified query this artifact uses is certified again.',
    })
  })
})
