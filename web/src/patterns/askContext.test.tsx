import { afterEach, describe, expect, it } from 'vitest'
import { readAskContext, withAskContext } from './askContext'

function at(path: string): Location {
  const url = new URL(path, 'http://localhost')
  return { pathname: url.pathname, search: url.search } as Location
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('readAskContext', () => {
  it('prefers what the page declares over a stale tab in the address', () => {
    document.body.innerHTML =
      '<span hidden data-ask-context=\'{"kind":"data_app","id":"cfo","label":"Finance Overview"}\'></span>'
    expect(readAskContext(document, at('/apps/view/cfo?tab=control-room'))).toEqual({
      kind: 'data_app',
      id: 'cfo',
      label: 'Finance Overview',
    })
  })

  it('names the artifact a page is showing by its heading', () => {
    document.body.innerHTML = '<main><h1>Q3 revenue review</h1></main>'
    expect(readAskContext(document, at('/artifacts/TRqez3'))).toEqual({
      kind: 'artifact',
      id: 'TRqez3',
      label: 'Q3 revenue review',
    })
  })

  it('reads tables, documents, collections, metrics and an open agent from the address', () => {
    expect(readAskContext(document, at('/catalog/t/deals_closed'))).toMatchObject({
      kind: 'table',
      id: 'deals_closed',
    })
    expect(readAskContext(document, at('/library/pricing/f/cf_1'))).toMatchObject({
      kind: 'document',
      id: 'cf_1',
    })
    expect(readAskContext(document, at('/library/pricing'))).toMatchObject({
      kind: 'collection',
      id: 'pricing',
    })
    expect(readAskContext(document, at('/metric-catalog/revenue/arr'))).toMatchObject({
      kind: 'metric',
      id: 'revenue/arr',
    })
    expect(readAskContext(document, at('/agents?open=a1'))).toMatchObject({
      kind: 'agent',
      id: 'a1',
    })
  })

  it('reads an app shown inside Agnes with the tab it is on', () => {
    expect(readAskContext(document, at('/apps/view/sales'))).toMatchObject({
      kind: 'data_app',
      id: 'sales',
    })
    expect(readAskContext(document, at('/apps/view/sales?tab=pipeline'))).toMatchObject({
      kind: 'data_app',
      id: 'sales/pipeline',
    })
  })

  it('has no context on pages that are not about one thing', () => {
    for (const path of ['/home', '/artifacts', '/artifacts/new', '/library', '/agents', '/chat']) {
      expect(readAskContext(document, at(path))).toBeNull()
    }
  })

  it('prefers what the page declares', () => {
    document.body.innerHTML =
      '<div data-ask-context=\'{"kind":"agent","id":"a9","label":"Pipeline watcher"}\'></div><h1>Other</h1>'
    expect(readAskContext(document, at('/home'))).toEqual({
      kind: 'agent',
      id: 'a9',
      label: 'Pipeline watcher',
    })
  })
})

describe('withAskContext', () => {
  it('puts one line naming the context above the question', () => {
    expect(
      withAskContext(' Why did it drop? ', { kind: 'artifact', id: 'x1', label: 'Q3 review' }),
    ).toBe('About the artifact “Q3 review” (artifact id: x1)\n\nWhy did it drop?')
    expect(withAskContext('Why?', null)).toBe('Why?')
  })
})
