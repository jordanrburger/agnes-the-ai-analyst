import { describe, expect, it } from 'vitest'
import type { ArtifactDetail, ArtifactVersion, PageContext } from './api'
import {
  accessMeta,
  atLeast,
  collectionManageHref,
  collectionPath,
  collectionViewHints,
  memberCollectionPath,
  readerVersion,
  collectionReaderHref,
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

  it('counts people shared directly beside the groups in the People & access summary', () => {
    const summary = (groups: number, people: number) =>
      accessMeta(artifact(), {
        ...baseContext,
        public_links: true,
        shared_groups: Array.from({ length: groups }, (_, i) => ({
          id: `g${i}`,
          name: `G${i}`,
          level: 'read',
          is_everyone: false,
        })),
        shared_people_count: people,
      })
    expect(summary(0, 8)).toBe('Groups · 8 people shared directly')
    expect(summary(2, 1)).toBe('Groups · 2 groups · 1 person shared directly')
    expect(summary(0, 0)).toBe('Groups · 0 groups')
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

  it('retains the known collection share ID across member reading and management', () => {
    const collection = 'parent-share-not-internal-id'
    expect(
      collectionReaderHref(
        'https://reader.example/p/child-share/v/3?vs=2&collection=old#s=private-draft',
        'https://reader.example/p/parent-share-not-internal-id',
        collection,
      ),
    ).toBe('https://reader.example/p/child-share/v/3?vs=2&collection=parent-share-not-internal-id')
    expect(collectionManageHref('child-internal-id', collection)).toBe(
      '/artifacts/child-internal-id?collection=parent-share-not-internal-id',
    )
    expect(
      collectionReaderHref(
        'https://other.example/p/child-share',
        'https://reader.example/p/parent-share-not-internal-id',
        collection,
      ),
    ).toBe('https://other.example/p/child-share')
    expect(
      collectionReaderHref(
        'https://reader.example/p/child-share/raw?v=3',
        'https://reader.example/p/parent-share-not-internal-id',
        collection,
      ),
    ).toBe('https://reader.example/p/child-share/raw?v=3')
    expect(collectionReaderHref('https://reader.example/p/child-share', undefined, undefined)).toBe(
      'https://reader.example/p/child-share',
    )
    expect(collectionManageHref('child-internal-id', undefined)).toBe(
      '/artifacts/child-internal-id',
    )
    expect(
      collectionReaderHref(
        '/p/child-share?v=7',
        'https://reader.example/p/parent-share',
        collection,
      ),
    ).toBe('https://reader.example/p/child-share?v=7&collection=parent-share-not-internal-id')
  })

  it('bounds navigation paths and falls back to an independent immediate parent', () => {
    expect(collectionPath('B', 'A,B', 'C')).toEqual(['A', 'B'])
    for (const path of ['A,A,B', 'A,C', 'C,A,B', 'A,'.repeat(520), 'a,b,c,d,e,f,g,h,B'])
      expect(collectionPath('B', path, 'C')).toEqual(['B'])
    expect(collectionPath(['B', 'D'], 'A,B')).toEqual([])
    expect(collectionPath('B', ['A,B', 'D,B'])).toEqual(['B'])
    expect(collectionPath('C', 'A,C', 'C')).toEqual([])
    expect(memberCollectionPath(['A', 'B'], 'C')).toEqual(['A', 'B', 'C'])
    expect(memberCollectionPath(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'], 'i')).toEqual(['i'])
  })

  it('round trips Page and artifact identities without form fragments or unrelated query data', () => {
    expect(
      collectionReaderHref(
        'https://reader.example/p/document-share/pages/page-id/v/4?secret=discard#s=private',
        'https://reader.example/p/document-share',
        'B',
        ['A', 'B'],
        collectionViewHints({
          collection_offset: '12',
          collection_q: 'revenue',
          collection_limit: '101',
        }),
      ),
    ).toBe(
      'https://reader.example/p/document-share/pages/page-id/v/4?collection=B&collection_path=A%2CB&collection_offset=12&collection_q=revenue',
    )
    expect(collectionManageHref('document-internal', 'B', ['A', 'B'])).toBe(
      '/artifacts/document-internal?collection=B&collection_path=A%2CB',
    )
    expect(collectionManageHref('B-internal', 'A', ['A'])).toBe(
      '/artifacts/B-internal?collection=A&collection_path=A',
    )
    expect(
      collectionViewHints({
        collection_q: ['a', 'b'],
        collection_offset: '-1',
        collection_position: '10000001',
      }),
    ).toEqual({})
    expect(collectionViewHints({ collection_offset: 12, collection_limit: 20 })).toEqual({
      collection_offset: '12',
      collection_limit: '20',
    })
    expect(readerVersion('7')).toBe(7)
    expect(readerVersion(['7', '8'])).toBeUndefined()
    expect(readerVersion('1e3')).toBeUndefined()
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
  shared_people_count: 0,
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
