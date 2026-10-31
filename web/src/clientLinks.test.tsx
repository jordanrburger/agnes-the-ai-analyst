import { describe, expect, it } from 'vitest'
import { clientHref } from './clientLinks'

const HERE = new URL('https://agnes.example/library?view=all')

function anchor(href: string, attributes: Record<string, string> = {}): HTMLAnchorElement {
  const a = document.createElement('a')
  a.href = new URL(href, HERE).href
  for (const [name, value] of Object.entries(attributes)) a.setAttribute(name, value)
  return a
}

describe('clientHref', () => {
  it.each([
    ['an in-app path', anchor('/artifacts?view=mine#top'), '/artifacts?view=mine#top'],
    ['another origin', anchor('https://example.com/artifacts'), null],
    ['a download', anchor('/api/export.csv', { download: '' }), null],
    ['a new tab', anchor('/artifacts', { target: '_blank' }), null],
    ['an explicit same tab', anchor('/artifacts', { target: '_self' }), '/artifacts'],
    ['a hash on this page', anchor('/library?view=all#section'), null],
  ])('%s', (_name, link, expected) => {
    expect(clientHref(link, HERE)).toBe(expected)
  })
})
