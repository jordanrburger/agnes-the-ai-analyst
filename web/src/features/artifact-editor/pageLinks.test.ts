import { describe, expect, it } from 'vitest'
import type { DraftPage, PageItem } from './api'
import { normalizeLink } from './EditorDialogs'
import { describeLink, linkTargets, pageHref, pageLinkId } from './pageLinks'

const ID = `ap_${'a'.repeat(32)}`
const OTHER = `ap_${'b'.repeat(32)}`

function page(id: string, title: string, position = 0, trashed?: string): PageItem {
  return { id, title, position, artifact_id: 'a1', source_type: 'markdown', trashed_at: trashed }
}

function draft(id: string, planned: string, title: string, position = 0): DraftPage {
  return { id, title, position, planned_page_id: planned, revision: 1, updated_at: 'x' }
}

describe('page link addresses', () => {
  it.each(['agnes-page:home', `agnes-page:${ID}`])('accepts %s', (href) => {
    expect(pageLinkId(href)).not.toBeNull()
    expect(normalizeLink(href)).toBe(href)
  })

  it.each([
    'agnes-page:',
    'agnes-page:Home',
    'agnes-page:home/',
    'agnes-page:home?x=1',
    'agnes-page:home#top',
    'agnes-page://home',
    'agnes-page:wc_123',
    'agnes-page:ap_zz',
    `agnes-page:${ID}x`,
    `agnes-page:${ID}%20`,
    'AGNES-PAGE:home',
    'javascript:alert(1)',
    'data:text/html,x',
  ])('rejects %s', (href) => {
    expect(pageLinkId(href)).toBeNull()
    expect(normalizeLink(href)).toBeNull()
  })

  it('builds the stored address from an id', () => {
    expect(pageHref('home')).toBe('agnes-page:home')
  })
})

describe('link targets', () => {
  const none = { id: 'x', title: '' }

  it('lists the homepage, live pages by position, then draft pages by their planned id', () => {
    const planned = `ap_${'d'.repeat(32)}`
    const targets = linkTargets({
      pages: [
        page(OTHER, 'Two', 2),
        page(ID, 'One', 1),
        page(`ap_${'c'.repeat(32)}`, 'Gone', 3, 't'),
      ],
      drafts: [draft('wc_1', planned, 'Draft', 1)],
      current: none,
    })
    expect(targets.map((target) => target.id)).toEqual(['home', ID, OTHER, planned])
  })

  it('uses the open draft page title as it is being edited', () => {
    const planned = `ap_${'d'.repeat(32)}`
    const targets = linkTargets({
      pages: [],
      drafts: [draft('wc_1', planned, 'Old')],
      current: { id: 'wc_1', title: 'Renamed' },
    })
    expect(targets.find((target) => target.id === planned)?.title).toBe('Renamed')
  })

  it('does not list the same page twice or a malformed id', () => {
    const targets = linkTargets({
      pages: [page(ID, 'One')],
      drafts: [draft('wc_1', ID, 'Dup'), draft('wc_2', 'bad', 'Bad')],
      current: none,
    })
    expect(targets.map((target) => target.id)).toEqual(['home', ID])
  })
})

describe('what a page link says on hover', () => {
  const targets = linkTargets({
    pages: [page(ID, 'Zebra')],
    drafts: [],
    current: { id: 'x', title: '' },
  })

  it('names the target page and differs from a missing page', () => {
    const known = describeLink(pageHref(ID), targets)
    const missing = describeLink(pageHref(OTHER), targets)
    expect(known).toContain('Zebra')
    expect(missing).toBeTruthy()
    expect(missing).not.toBe(known)
    expect(missing).not.toContain('Zebra')
  })

  it('says nothing about ordinary links', () => {
    expect(describeLink('https://example.com', targets)).toBeNull()
  })
})
