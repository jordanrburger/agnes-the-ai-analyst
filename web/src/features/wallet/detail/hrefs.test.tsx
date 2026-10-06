import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PersonName } from '../ui'
import { mandateHref, merchantHref, personHref } from './hrefs'

describe('detail hrefs', () => {
  it('builds each detail path from its id', () => {
    expect(personHref('user-ada')).toBe('/wallet/allowances/user-ada')
    expect(merchantHref('mer1')).toBe('/wallet/merchants/mer1')
    expect(mandateHref('m1')).toBe('/wallet/mandates/m1')
  })

  it('encodes an id that is not a plain path segment', () => {
    expect(personHref('a/b?c')).toBe('/wallet/allowances/a%2Fb%3Fc')
  })

  it('a person name links to the person page', () => {
    render(<PersonName person={{ id: 'user-ada', name: 'Ada', email: null, deleted: false }} />)
    expect(screen.getByRole('link', { name: 'Ada' }).getAttribute('href')).toBe(
      '/wallet/allowances/user-ada',
    )
  })

  it('a deleted person is not a link', () => {
    render(<PersonName person={{ id: 'user-gone', name: null, email: null, deleted: true }} />)
    expect(screen.queryByRole('link')).toBeNull()
  })
})
