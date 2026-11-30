import { describe, expect, it } from 'vitest'
import { splitAskContext } from '../chat/askContextBlock'
import { withAskContext } from '../../patterns/askContext'
import type { DecisionCard } from '../chat/model'
import {
  appAskContext,
  askAvailability,
  askedTab,
  askPlaceholder,
  askTabId,
  canTypeAnswer,
  lastAsked,
  starterQuestions,
  typedAnswer,
  waitingOn,
} from './askModel'

const settingsHref = '/apps/detail/sales'

describe('appAskContext', () => {
  it('names the app alone on its root tab', () => {
    expect(appAskContext('sales', 'Sales', { id: '_root', label: 'Sales' })).toEqual({
      kind: 'data_app',
      id: 'sales',
      label: 'Sales',
    })
    expect(askTabId({ id: '_root', label: 'Sales' })).toBeNull()
  })

  it('carries the declared tab and survives the question line round trip', () => {
    const context = appAskContext('sales', 'Sales', { id: 'pipeline', label: 'Pipeline' })
    expect(context.id).toBe('sales/pipeline')
    const split = splitAskContext(withAskContext('Why is it down?', context))
    expect(split?.context).toEqual(context)
    expect(split?.question).toBe('Why is it down?')
  })
})

describe('askAvailability', () => {
  const off = { accessFailed: false, settingsHref }

  it('is enabled only when agent access is ready', () => {
    expect(askAvailability({ ...off, accessStatus: 'ready' })).toEqual({ enabled: true })
  })

  it('says why and where to fix it for every other state', () => {
    for (const status of ['off', 'needs_description', 'needs_sync']) {
      const result = askAvailability({ ...off, accessStatus: status })
      expect(result.enabled).toBe(false)
      if (!result.enabled) {
        expect(result.reason.length).toBeGreaterThan(10)
        expect(result.link?.href).toBe(settingsHref)
      }
    }
    expect(askAvailability({ ...off, accessStatus: 'off' })).toMatchObject({
      reason: 'Allow agents to read this app in the app settings first.',
    })
  })

  it('does not point at the settings while the state is unknown or failed', () => {
    expect(askAvailability({ ...off, accessStatus: undefined })).toMatchObject({
      enabled: false,
      link: null,
    })
    expect(
      askAvailability({ accessFailed: true, accessStatus: undefined, settingsHref }),
    ).toMatchObject({
      enabled: false,
      link: null,
    })
  })
})

describe('askedTab', () => {
  const tab = { id: 'control-room', label: 'Control Room' }

  it('names the page Agnes opened while the person has not moved inside the app', () => {
    expect(askedTab(tab, true)).toBe(tab)
  })

  it('drops the page once the person may have moved, so the question is about the app', () => {
    expect(askedTab(tab, false)).toBeNull()
    expect(appAskContext('cfo', 'Finance Overview', askedTab(tab, false))).toEqual({
      kind: 'data_app',
      id: 'cfo',
      label: 'Finance Overview',
    })
  })
})

describe('askPlaceholder', () => {
  it('says what Agnes reads, or falls back to this app', () => {
    expect(askPlaceholder('Agnes', 'Finance Overview — Control Room')).toBe(
      'Ask Agnes about Finance Overview — Control Room…',
    )
    expect(askPlaceholder('Agnes')).toBe('Ask Agnes about this app…')
  })
})

describe('waiting cards', () => {
  const question = {
    kind: 'question',
    requestId: 'q1',
    questions: [{ question: 'Who will use this?', multiSelect: false, options: [] }],
    decision: null,
    answers: {},
    sending: false,
  } as unknown as DecisionCard
  const approval = { kind: 'approval', requestId: 'a1', decision: null } as unknown as DecisionCard

  it('says what Agnes is waiting on, question first', () => {
    expect(waitingOn([])).toBeNull()
    expect(waitingOn([approval])).toBe('approval')
    expect(waitingOn([approval, question])).toBe('question')
  })

  it('turns typed text into the answer to a waiting single question', () => {
    expect(typedAnswer([question], ' Finance team ')).toEqual({
      requestId: 'q1',
      answers: { 'Who will use this?': 'Finance team' },
    })
    expect(typedAnswer([approval], 'yes')).toBeNull()
    expect(typedAnswer([question], '  ')).toBeNull()
  })

  it('offers typing only to a card with one question', () => {
    const several = {
      ...question,
      questions: [
        { question: 'Which department?', multiSelect: false, options: [] },
        { question: 'Which period?', multiSelect: false, options: [] },
      ],
    } as unknown as DecisionCard
    expect(canTypeAnswer([question])).toBe(true)
    expect(canTypeAnswer([several])).toBe(false)
    expect(typedAnswer([several], 'Finance')).toBeNull()
  })
})

describe('lastAsked', () => {
  it('asks again the last question of the shown conversation, without its page line', () => {
    const context = appAskContext('finance', 'Finance Overview', { id: 'cash', label: 'Cash' })
    expect(lastAsked(['Revenue?', withAskContext('Why is cash down?', context)])).toBe(
      'Why is cash down?',
    )
    expect(lastAsked(['Plain question'])).toBe('Plain question')
    expect(lastAsked([])).toBeNull()
  })
})

describe('starterQuestions', () => {
  it("uses the app's pages, three at most", () => {
    expect(
      starterQuestions('Finance Overview', [
        { id: '_root', label: 'Finance Overview' },
        { id: 'control-room', label: 'Control Room' },
        { id: 'financials', label: 'Financials' },
        { id: 'planning', label: 'Planning' },
      ]),
    ).toEqual([
      'What needs my attention in Finance Overview today?',
      'What changed on Control Room this week?',
      'What changed on Financials this week?',
    ])
    expect(starterQuestions('Finance Overview', [])).toHaveLength(2)
  })
})
