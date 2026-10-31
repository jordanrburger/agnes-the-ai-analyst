import { describe, expect, it } from 'vitest'
import type { ArtifactDetail, ArtifactVersion, PageContext } from './api'
import {
  atLeast,
  firstVersions,
  keywordsProblem,
  listHref,
  metaLine,
  parseKeywords,
  parseUnified,
  reachLabel,
  shareLinks,
} from './model'

const artifact = (over: Partial<ArtifactDetail> = {}): ArtifactDetail => ({ id: 'a1', ...over })
const version = (number: number): ArtifactVersion => ({ number })

describe('artifact detail model', () => {
  it('orders access levels', () => {
    expect(atLeast('owner', 'manage')).toBe(true)
    expect(atLeast('contribute', 'manage')).toBe(false)
  })

  it('accepts only a safe list return target', () => {
    expect(listHref('/artifacts?view=mine')).toBe('/artifacts?view=mine')
    expect(listHref('/artifacts-filters?q=x')).toBe('/artifacts?q=x')
    expect(listHref('//evil.example')).toBe('/artifacts')
    expect(listHref(undefined)).toBe('/artifacts')
  })

  it('labels the reach and falls back when public links are off', () => {
    expect(reachLabel(artifact({ visibility: 'public' }), true)).toBe('Public link')
    expect(reachLabel(artifact({ visibility: 'public' }), false)).toBe('Groups')
    expect(
      reachLabel(artifact({ visibility: 'instance', instance_audience: 'everyone' }), true),
    ).toBe('Everyone')
  })

  it('builds the meta line from the head version and open comments', () => {
    const context: Pick<PageContext, 'public_links' | 'threads_open'> = {
      public_links: true,
      threads_open: 2,
    }
    expect(
      metaLine(artifact({ visibility: 'public', head_version: 3 }), { ...baseContext, ...context }),
    ).toEqual(['Public link', 'Current version v3', '2 open comments'])
  })

  it('offers the four links to copy', () => {
    expect(
      shareLinks(
        artifact({
          url: 'https://r/x',
          review_url: 'https://r/x/review',
          raw_url: 'https://r/x/raw',
        }),
      ).map((l) => l.label),
    ).toEqual(['reader', 'review', 'presentation', 'raw'])
    expect(shareLinks(artifact())).toEqual([])
  })

  it('shows the head plus the nine newest other versions', () => {
    const versions = Array.from({ length: 14 }, (_, i) => version(i + 1))
    const shown = firstVersions(versions, 2).map((v) => v.number)
    expect(shown).toHaveLength(10)
    expect(shown).toContain(2)
    expect(shown[0]).toBe(14)
  })

  it('parses and bounds public tags', () => {
    expect(parseKeywords(' Revenue, q3,revenue ,')).toEqual(['revenue', 'q3'])
    expect(keywordsProblem(['x'.repeat(41)])).not.toBeNull()
  })

  it('folds the gap before a later hunk', () => {
    const lines = parseUnified('@@ -1,1 +1,1 @@\n-a\n+b\n@@ -10,1 +10,1 @@\n-c\n+d\n')
    expect(lines.find((l) => l.kind === 'hunk')?.gap).toBe(8)
  })

  it('numbers unified diff lines', () => {
    const lines = parseUnified('--- a\n+++ b\n@@ -1,2 +1,2 @@\n same\n-old\n+new\n')
    expect(lines.map((l) => [l.kind, l.oldNumber, l.newNumber])).toEqual([
      ['context', 1, 1],
      ['remove', 2, null],
      ['add', null, 2],
    ])
  })
})

const baseContext: PageContext = {
  settings_redesign_enabled: false,
  knowledge_spaces_enabled: false,
  collection_reader_enabled: false,
  is_collection: false,
  has_pages: false,
  level: 'read',
  is_owner: false,
  is_page_admin: false,
  owner_label: 'Dana',
  threads_open: 0,
  can_edit_summary: false,
  summary_ai_available: false,
  tags_link_to_list: false,
  public_links: true,
  chat_switch: false,
  reach: { who: { text: 'Only Dana' }, data: { text: 'No live data.' }, checks: [], ok: true },
}
