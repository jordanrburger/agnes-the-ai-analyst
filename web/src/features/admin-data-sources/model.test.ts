import { describe, expect, it } from 'vitest'
import { searchText, sourceCardProps, sourcePipeline, sourceStatus } from './model'
import type { DataSource } from './types'

const keboola = (over: Partial<DataSource> = {}): DataSource => ({
  id: 'c1',
  name: 'Sales warehouse',
  source_type: 'keboola',
  derived: false,
  is_default: true,
  tables: { count: 12, basis: 'connection', unlinked: 0, distributable: 12, unpackaged: 0 },
  sync: { errors: 0, last_sync: null, age_minutes: null },
  semantic: { token: true, metrics: 1, terms: 0 },
  feeds: { packages: 2, groups: 1, people: 18 },
  ...over,
})

type FileCell = NonNullable<DataSource['file_source']>

const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString()

const sharepoint = (
  cell: Pick<FileCell, 'certificate_status' | 'crawl_status' | 'collections_no_group'> &
    Partial<Pick<FileCell, 'content_sync'>>,
): DataSource => ({
  id: 's1',
  name: 'Team documents',
  source_type: 'sharepoint',
  derived: false,
  is_default: false,
  file_source: {
    collections_total: 0,
    groups_matched: 0,
    group_names: [],
    document_permissions: false,
    extraction_ready: true,
    facts_extraction_ready: true,
    ...cell,
  },
})

describe('sourceStatus', () => {
  it('ranks a failing sync above an empty or undelivered source', () => {
    const s = keboola({
      sync: { errors: 2, last_sync: null, age_minutes: null },
      tables: { count: 0, basis: 'connection', unlinked: 0, distributable: 0, unpackaged: 0 },
    })
    expect(sourceStatus(s)).toEqual({ tone: 'failed', reason: '2 failing syncs' })
  })

  it('says no tables before reaches nobody', () => {
    const s = keboola({
      tables: { count: 0, basis: 'connection', unlinked: 0, distributable: 0, unpackaged: 0 },
      feeds: { packages: 0, groups: 0, people: 0 },
    })
    expect(sourceStatus(s)).toEqual({ tone: 'needs-you', reason: 'No tables yet' })
  })

  const nextStep = (key: 'package' | 'share' | 'people') => ({
    key,
    text: '',
    cta: '',
    href: '',
    verify_cta: null,
    verify_href: null,
  })

  it('counts unlinked tables as tables', () => {
    const s = keboola({
      tables: { count: 0, basis: 'source_type', unlinked: 3, distributable: 3, unpackaged: 3 },
      feeds: { packages: 0, groups: 0, people: 0, next: nextStep('package') },
    })
    expect(sourceStatus(s)?.tone).toBe('needs-you')
  })

  it.each(['package', 'share', 'people'] as const)(
    'asks for the server next step %s even when packages exist',
    (key) => {
      const s = keboola({ feeds: { packages: 2, groups: 0, people: 0, next: nextStep(key) } })
      expect(sourceStatus(s)?.tone).toBe('needs-you')
    },
  )

  it('asks for delivery of unlinked-only tables the server cannot attribute', () => {
    const s = keboola({
      tables: { count: 0, basis: 'source_type', unlinked: 3, distributable: 0, unpackaged: 0 },
      feeds: { packages: 0, groups: 0, people: 0 },
    })
    expect(sourceStatus(s)?.tone).toBe('needs-you')
  })

  it('settles a remote-only source the server asks nothing of', () => {
    const s = keboola({
      tables: { count: 4, basis: 'connection', unlinked: 0, distributable: 0, unpackaged: 0 },
      feeds: { packages: 0, groups: 0, people: 0 },
    })
    expect(sourceStatus(s)?.tone).toBe('ready')
  })

  it('is settled when the chain is complete', () => {
    expect(sourceStatus(keboola())?.tone).toBe('ready')
  })

  it.each([
    [{ certificate_status: 'expired', crawl_status: 'running', collections_no_group: 0 }, 'failed'],
    [{ certificate_status: 'ok', crawl_status: 'stalled', collections_no_group: 0 }, 'stuck'],
    [{ certificate_status: 'ok', crawl_status: 'running', collections_no_group: 0 }, 'running'],
    [
      { certificate_status: 'expiring_soon', crawl_status: 'done', collections_no_group: 0 },
      'needs-you',
    ],
    [{ certificate_status: 'ok', crawl_status: 'done', collections_no_group: 2 }, 'needs-you'],
    [{ certificate_status: 'ok', crawl_status: 'done', collections_no_group: 0 }, 'ready'],
    [{ certificate_status: null, crawl_status: null, collections_no_group: 0 }, 'scheduled'],
    [
      { certificate_status: 'expiring_soon', crawl_status: null, collections_no_group: 0 },
      'needs-you',
    ],
    [{ certificate_status: 'ok', crawl_status: null, collections_no_group: 2 }, 'needs-you'],
    [
      { certificate_status: 'ok', crawl_status: 'interrupted', collections_no_group: 0 },
      'needs-you',
    ],
    [
      {
        certificate_status: 'ok',
        crawl_status: 'interrupted',
        collections_no_group: 0,
        content_sync: { synced_at: minutesAgo(5), drives: 2 },
      },
      'ready',
    ],
    [
      {
        certificate_status: 'ok',
        crawl_status: 'failed',
        collections_no_group: 0,
        content_sync: { synced_at: minutesAgo(5), drives: 2 },
      },
      'ready',
    ],
    [
      {
        certificate_status: 'ok',
        crawl_status: 'done',
        collections_no_group: 2,
        content_sync: { synced_at: minutesAgo(90), drives: 2 },
      },
      'stuck',
    ],
    [
      {
        certificate_status: 'ok',
        crawl_status: 'done',
        collections_no_group: 0,
        content_sync: { synced_at: null, drives: 2 },
      },
      'scheduled',
    ],
  ] as const)('folds a SharePoint cell %o to %s', (cell, tone) => {
    expect(sourceStatus(sharepoint(cell))?.tone).toBe(tone)
  })
})

describe('sourcePipeline', () => {
  it('reads tables, sync, semantic layer and feeds for a Keboola source', () => {
    expect(sourcePipeline(keboola()).map((f) => f.label)).toEqual([
      'Tables',
      'Sync',
      'Semantic layer',
      'Feeds',
    ])
  })

  it('shows the cost guard instead of sync for a live-queried source', () => {
    const s = keboola({
      source_type: 'bigquery',
      semantic: null,
      cost: { scan: '5 GiB', materialize: '10 GiB' },
      feeds: { packages: 1, groups: 0, people: -1 },
    })
    expect(sourcePipeline(s).map((f) => f.label)).toEqual(['Tables', 'Cost guard', 'Feeds'])
  })

  it('names sync in the connector own words', () => {
    const jira = keboola({ source_type: 'jira', semantic: null })
    expect(sourcePipeline(jira)[1]?.label).toBe('Webhook')
  })
})

describe('sourceCardProps', () => {
  it('carries the server next step and its verify link', () => {
    const s = keboola({
      feeds: {
        packages: 0,
        groups: 0,
        people: 0,
        next: {
          key: 'package',
          text: '12 tables reach nobody yet.',
          cta: 'Bundle into a data package',
          href: '/admin/data-packages/new',
          verify_cta: 'Preview a Library',
          verify_href: '/admin/access?lens=simulate',
        },
      },
    })
    expect(sourceCardProps(s)).toMatchObject({
      kind: 'Keboola',
      status: 'needs-you',
      reason: 'Reaches nobody',
      next: {
        cta: 'Bundle into a data package',
        verify: { label: 'Preview a Library', href: '/admin/access?lens=simulate' },
      },
    })
  })
})

describe('searchText', () => {
  it('matches a source by name, kind label and subtitle', () => {
    expect(searchText(keboola({ subtitle: 'eu-central' }))).toEqual([
      'Sales warehouse',
      'Keboola',
      'eu-central',
    ])
  })
})
