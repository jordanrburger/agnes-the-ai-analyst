import { describe, expect, it } from 'vitest'
import { bodyParts, detailsSrc, panelFor, replyIdFromUrl, threadIdFromUrl } from './panelFor'
import { summaryFor } from './summaryFor'

describe('threadIdFromUrl', () => {
  it.each([
    ['https://reader.example.com/p/sh_9f2/review#rv-thread-th_41', 'th_41'],
    ['/p/x/review#rv-thread-abc-123', 'abc-123'],
    ['https://reader.example.com/p/sh_9f2', null],
    ['https://reader.example.com/p/sh_9f2#other', null],
    [null, null],
    ['not a url at all %%', null],
  ])('%s -> %s', (url, expected) => {
    expect(threadIdFromUrl(url)).toBe(expected)
  })
})

describe('replyIdFromUrl', () => {
  it.each([
    ['https://reader.example.com/p/sh_9f2/review#rv-reply-rp_2', 'rp_2'],
    ['https://reader.example.com/p/sh_9f2/review#rv-thread-th_1', null],
    [null, null],
  ])('%s -> %s', (url, expected) => {
    expect(replyIdFromUrl(url)).toBe(expected)
  })
})

describe('panelFor app signals', () => {
  it('opens a signal by the app in its url and the signal id after the app id', () => {
    expect(
      panelFor({
        kind: 'data_app_signal',
        url: '/apps/view/cfo-daily-os?tab=signals',
        target_id: 'app_87988231e7fe:COMP-001',
      }),
    ).toEqual({ name: 'app_signal', slug: 'cfo-daily-os', signalId: 'COMP-001' })
    expect(panelFor({ kind: 'data_app_signal', url: '/inbox', target_id: 'app_1:x' })).toBeNull()
  })
})

describe('panelFor kinds', () => {
  it('gives an ownership offer its panel by transfer id, with or without a url', () => {
    expect(
      panelFor({
        kind: 'artifact_ownership_offer',
        url: null,
        target_type: 'artifact_ownership_transfer',
        target_id: 'tr_1',
      }),
    ).toEqual({ name: 'ownership_offer', transferId: 'tr_1' })
  })

  it('opens the review for an agent share request in the admin queue only', () => {
    const base = { kind: 'admin_queue', url: '/x', target_id: 'r1' }
    expect(panelFor({ ...base, target_type: 'agent_share_requests' })).toEqual({
      name: 'share_request',
      requestId: 'r1',
    })
    expect(panelFor({ ...base, target_type: 'store_submissions' })).toBeNull()
  })

  it('gives a question ask its panel by ask id', () => {
    expect(
      panelFor({
        kind: 'memory_question_ask',
        url: '/inbox',
        target_type: 'memory_question_ask',
        target_id: 'ask_1',
      }),
    ).toEqual({ name: 'question_ask', askId: 'ask_1' })
  })

  it('gives an agent sharing change its panel', () => {
    expect(panelFor({ kind: 'agent_share_changed', url: '/x', target_id: 'a1' })).toEqual({
      name: 'sharing',
      agentId: 'a1',
      kind: 'agent_share_changed',
    })
  })
})

describe('panelFor', () => {
  it('opens a mention panel only when the artifact and the thread are known', () => {
    const url = 'https://reader.example.com/p/s/review#rv-thread-th_1'
    expect(panelFor({ kind: 'artifact_mention', url, target_id: 'a1' })).toEqual({
      name: 'mention',
      artifactId: 'a1',
      threadId: 'th_1',
      replyId: null,
      openUrl: url,
    })
    expect(panelFor({ kind: 'artifact_mention', url: null, target_id: 'a1' })).toBeNull()
    expect(panelFor({ kind: 'artifact_mention', url, target_id: null })).toBeNull()
  })

  it('opens a mention panel for a reply link, resolved to its thread later', () => {
    const url = 'https://reader.example.com/p/s/review#rv-reply-rp_2'
    expect(panelFor({ kind: 'artifact_mention', url, target_id: 'a1' })).toEqual({
      name: 'mention',
      artifactId: 'a1',
      threadId: null,
      replyId: 'rp_2',
      openUrl: url,
    })
  })

  it('opens a share panel for a share', () => {
    expect(panelFor({ kind: 'artifact_share', url: null, target_id: 'a1' })).toEqual({
      name: 'share',
      artifactId: 'a1',
      openUrl: null,
    })
  })

  it('leaves every other kind to the summary', () => {
    expect(panelFor({ kind: 'artifact_watch', url: '/chat?session=1', target_id: 'a1' })).toBeNull()
  })

  it('frames the in-app artifact page embedded', () => {
    expect(detailsSrc('art 7')).toBe('/artifacts/art%207?embedded=1')
  })
})

describe('bodyParts', () => {
  it('splits the event from the people and details', () => {
    expect(bodyParts('Shared with you · Jana Nováková · Editor')).toEqual({
      event: 'Shared with you',
      details: ['Jana Nováková', 'Editor'],
    })
    expect(bodyParts(null)).toEqual({ event: '', details: [] })
  })
})

describe('summaryFor', () => {
  it('names the event and gives declined access no dead-end action', () => {
    expect(
      summaryFor({
        kind: 'artifact_access_request_declined',
        title: 'Q3 revenue plan',
        body: 'Access declined · Jana Nováková',
        url: null,
      }),
    ).toEqual({ headline: 'Access declined', detail: 'Jana Nováková', action: null })
  })

  it('sends a removed submission to the store', () => {
    expect(
      summaryFor({
        kind: 'store_submission',
        title: 'Sales helper',
        body: 'Removed by Petr Novák',
        url: null,
      }).action,
    ).toEqual({ label: 'Open the store', href: '/marketplace' })
  })

  it.each([
    ['agent_share_decision', '/agents?open=ag_1', 'Open agent'],
    ['agent_share_changed', '/agents?open=ag_1', 'Open agent'],
    ['artifact_watch', '/chat?session=s1', 'Open the chat'],
    ['something_new', '/somewhere', 'Open page'],
  ])('%s gets %s', (kind, href, label) => {
    expect(summaryFor({ kind, title: 'T', body: 'Event', url: href }).action).toEqual({
      label,
      href,
    })
  })

  it('falls back to the title when there is no body', () => {
    expect(summaryFor({ kind: 'x', title: 'Hello', body: null, url: null })).toEqual({
      headline: 'Hello',
      detail: null,
      action: null,
    })
  })

  it.each(['chat_approval', 'chat_question'])(
    '%s keeps its title as the headline and its body as the detail',
    (kind) => {
      const item = { kind, title: 'T', body: 'B', url: '/chat?session=s1' }
      const view = summaryFor(item)
      expect(view.headline).toBe(item.title)
      expect(view.detail).toBe(item.body)
      expect(view.action?.href).toBe(item.url)
    },
  )
})
