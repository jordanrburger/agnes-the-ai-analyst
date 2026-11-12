import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { NothingFound } from './NothingFound'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { chromium, type Browser } from '@playwright/test'
import { renderToStaticMarkup } from 'react-dom/server'
import type { Facet, FacetSelection } from './facets'
import { IndexPage, type IndexAside, type IndexViewsModel, type QueryLike } from '.'

interface Row {
  id: string
  name: string
  kind: 'Report' | 'Dataset'
}

const ROWS: Row[] = [
  { id: '1', name: 'alpha', kind: 'Report' },
  { id: '2', name: 'beta', kind: 'Dataset' },
  { id: '3', name: 'gamma', kind: 'Dataset' },
]

const FACETS: Facet<Row>[] = [{ key: 'kind', label: 'Kind', values: (r) => [r.kind] }]
const COLUMNS = [{ id: 'name', header: 'Name', cell: (r: Row) => r.name }]
const MESSAGES = { loading: 'Loading', empty: 'Nothing yet', failed: 'Failed' }
const DATA: QueryLike<Row[]> = { data: ROWS, isPending: false, isError: false }

const VIEWS: IndexViewsModel = {
  tabs: [
    { id: 'all', label: 'All rows', lede: 'Every row.', href: '#all' },
    { id: 'mine', label: 'Mine', lede: 'Rows you own.', href: '#mine' },
  ],
  activeId: 'mine',
  onSelect: () => undefined,
}

function Harness({
  initial = {},
  query = DATA,
  views = VIEWS,
  changed = false,
}: {
  initial?: FacetSelection
  query?: QueryLike<Row[]>
  views?: IndexViewsModel
  changed?: boolean
}) {
  const [selection, setSelection] = useState<FacetSelection>(initial)
  return (
    <IndexPage<Row>
      header={{ title: 'Rows', count: 'auto' }}
      viewsModel={{
        ...views,
        saved: {
          views: [],
          changed,
          onCreate: () => undefined,
          onUpdate: () => undefined,
        },
      }}
      query={query}
      facets={{
        label: 'Filter rows',
        list: FACETS,
        selection,
        onChange: setSelection,
        noun: 'row',
      }}
      body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
    />
  )
}

describe('IndexPage — views model', () => {
  it('keeps the page title, takes the lede from the active view and counts the narrowed rows', () => {
    render(<Harness initial={{ kind: ['Dataset'] }} />)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Rows')
    expect(screen.getByRole('heading', { level: 1 })).not.toHaveTextContent('Mine')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('2 of 3')
    expect(screen.getByText('Rows you own.')).toBeInTheDocument()
  })

  it('counts a truncated list with a plus', () => {
    render(<Harness query={{ ...DATA, truncated: true }} />)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('3+')
  })

  it('offers Save as view in the filter bar once the view changed', () => {
    render(<Harness initial={{ kind: ['Report'] }} changed />)
    expect(screen.getByRole('button', { name: 'Save as view' })).toBeInTheDocument()
  })
})

describe('IndexPage — nothing found', () => {
  it('suggests the filter to remove and applies it', async () => {
    const onChange = vi.fn()
    render(
      <IndexPage<Row>
        header={{ title: 'Rows' }}
        query={DATA}
        search={{
          label: 'Search rows',
          value: 'alpha',
          onChange: () => undefined,
          searchText: (r) => r.name,
        }}
        facets={{
          label: 'Filter rows',
          list: FACETS,
          selection: { kind: ['Dataset'] },
          onChange,
          noun: 'row',
        }}
        body={{
          columns: COLUMNS,
          rowKey: (r) => r.id,
          messages: { ...MESSAGES, nothingFoundExtra: <p>Extra from the page</p> },
        }}
      />,
    )
    expect(screen.getByText('Extra from the page')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove “Kind: Dataset” — shows 1' }))
    expect(onChange).toHaveBeenCalledWith({})
  })
})

describe('IndexPage — display', () => {
  it('groups and orders the rows from the structured display', () => {
    render(
      <IndexPage<Row>
        header={{ title: 'Rows' }}
        query={DATA}
        display={{
          grouping: {
            items: [{ id: 'kind', label: 'Kind', groupOf: (r) => r.kind }],
            value: 'kind',
            onChange: () => undefined,
          },
          ordering: {
            items: [{ id: 'name', label: 'Name', compare: (a, b) => b.name.localeCompare(a.name) }],
            value: 'name',
            onChange: () => undefined,
          },
        }}
        body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
      />,
    )
    expect(screen.getByRole('button', { name: /Dataset/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Report/ })).toBeInTheDocument()
    const cells = screen.getAllByRole('cell').map((c) => c.textContent)
    expect(cells.indexOf('gamma')).toBeLessThan(cells.indexOf('beta'))
  })
})

describe('IndexPage — server search and load more', () => {
  it('leaves matching to the server and loads the next page on request', async () => {
    const onLoad = vi.fn()
    render(
      <IndexPage<Row>
        header={{ title: 'Rows' }}
        query={{
          ...DATA,
          total: 9,
          truncated: true,
          more: { busy: false, auto: false, onLoad },
        }}
        search={{ label: 'Search rows', value: 'zzz', onChange: () => undefined, server: true }}
        body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
      />,
    )
    expect(screen.getByText('alpha')).toBeInTheDocument()
    expect(screen.getByText(/Loaded 3 of 9/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Load more' }))
    expect(onLoad).toHaveBeenCalledTimes(1)
  })
})

describe('IndexPage — aside', () => {
  const aside = (onClose: () => void): IndexAside => ({
    open: true,
    label: 'Row details',
    onClose,
    title: 'alpha',
    content: <p>Details body</p>,
    bar: {
      buttons: <button type="button">Share</button>,
      menu: [{ label: 'Copy link' }],
      fullPage: { href: '#full', label: 'Open full page' },
    },
  })

  it('shows the panel with its action bar and closes from the bar', async () => {
    const onClose = vi.fn()
    render(
      <IndexPage<Row>
        header={{ title: 'Rows' }}
        query={DATA}
        aside={aside(onClose)}
        body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
      />,
    )
    const panel = within(await screen.findByRole('dialog', { name: 'alpha' }))
    expect(panel.getByRole('button', { name: 'Share' })).toBeInTheDocument()
    expect(panel.getByRole('button', { name: 'More actions' })).toBeInTheDocument()
    expect(panel.getByRole('link', { name: 'Open full page' })).toHaveAttribute('href', '#full')
    await userEvent.click(panel.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalled()
  })
})

describe('NothingFound query isolation', () => {
  let browser: Browser

  beforeAll(async () => {
    browser = await chromium.launch({ headless: true })
  })

  afterAll(async () => {
    await browser?.close()
  })

  it.each(['مرحبا\u202eevil', 'ordinary LTR query', 'x'.repeat(2000)])(
    'TEAG-928 contains query direction controls without changing surrounding text: %s',
    async (term) => {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
      try {
        const marker = 'teag928-control-query'
        const where = 'teag928boundary'
        const renderMessage = (query: string) =>
          renderToStaticMarkup(<NothingFound term={query} filtered where={where} />)
        await page.setContent(renderMessage(marker))
        const surrounding = (await page.locator('body').textContent())?.replace(marker, '')
        await page.setContent(renderMessage(term))
        const observed = await page.evaluate(
          ({ term, where }) => {
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
            let node = walker.nextNode()
            while (node && !node.textContent?.includes(where)) node = walker.nextNode()
            if (!node) throw new Error('Missing surrounding boundary text')
            const start = node.textContent!.indexOf(where)
            const range = document.createRange()
            range.setStart(node, start)
            range.setEnd(node, start + 1)
            const first = range.getBoundingClientRect()
            range.setStart(node, start + where.length - 1)
            range.setEnd(node, start + where.length)
            const last = range.getBoundingClientRect()
            return {
              queryPreserved: document.body.textContent?.includes(term),
              surrounding: document.body.textContent?.replace(term, ''),
              boundaryReadsLeftToRight: first.left < last.left && first.top === last.top,
            }
          },
          { term, where },
        )
        expect(observed.queryPreserved).toBe(true)
        expect(observed.surrounding).toBe(surrounding)
        expect(observed.boundaryReadsLeftToRight).toBe(true)
      } finally {
        await page.close()
      }
    },
  )
})
