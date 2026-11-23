import { TooltipProvider } from '@keboola/design'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ArtifactCard, readerUrl, type RowContext } from './columns'
import { SearchModeBadge } from './SearchModeBadge'
import type { ArtifactRowData } from './types'

const noop = () => undefined

const ctx = (searchMode: boolean, pageLinks: boolean): RowContext => ({
  me: 'u-me',
  checked: new Set(),
  onCheck: noop,
  detailsHref: (r) => `#${r.id}`,
  onWatch: noop,
  onCopyLink: noop,
  onSetStatus: noop,
  onTrash: noop,
  onRestore: noop,
  searchMode,
  pageLinks,
})

const row = (extra: Partial<ArtifactRowData>): ArtifactRowData =>
  ({
    id: 'a1',
    title: 'Quarterly review',
    status: 'final',
    owner_user_id: 'u-me',
    owner_name: 'Ada',
    access_label: 'only_owner',
    created_at: '2026-10-15T18:24:00Z',
    updated_at: '2026-10-22T16:27:00Z',
    url: 'https://reader.test/p/abc',
    capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
    ...extra,
  }) as ArtifactRowData

function draw(r: ArtifactRowData, searchMode: boolean, pageLinks = searchMode) {
  return render(
    <TooltipProvider>
      <ArtifactCard row={r} ctx={ctx(searchMode, pageLinks)} />
    </TooltipProvider>,
  )
}

const titleLink = () => screen.getByRole('link', { name: /Quarterly review/ }).getAttribute('href')
const matched = (container: HTMLElement) => container.querySelector('[data-matched-section]')

describe('search rows', () => {
  it('shows the matched Page, section and snippet, and opens the Page', () => {
    const { container } = draw(
      row({
        search_snippet: 'Revenue <mark>grew</mark> fast',
        best_section: { heading: 'Results', snippet: 'x', page_id: 'pg_1', page_title: 'Finance' },
      }),
      true,
    )
    expect(matched(container)?.textContent).toContain('Finance')
    expect(matched(container)?.textContent).toContain('Results')
    expect(container.textContent).toContain('Revenue grew fast')
    expect(titleLink()).toBe('https://reader.test/p/abc/pages/pg_1')
  })

  it('leaves the artifact title out of the matched section', () => {
    const section = (heading: string) => ({
      heading,
      snippet: 'x',
      page_id: null,
      page_title: null,
    })
    const nested = draw(row({ best_section: section('Quarterly review > Results') }), true)
    expect(matched(nested.container)?.textContent).toBe('Results')
    nested.unmount()
    const same = draw(row({ best_section: section('Quarterly review') }), true)
    expect(matched(same.container)).toBeNull()
  })

  it('shows the heading of the home document and keeps its link', () => {
    const { container } = draw(
      row({
        search_snippet: 'text',
        best_section: { heading: 'Intro', snippet: 'x', page_id: null, page_title: null },
      }),
      true,
    )
    expect(matched(container)?.textContent).toContain('Intro')
    expect(titleLink()).toBe('https://reader.test/p/abc')
  })

  it('shows no matched section without a search mode', () => {
    const { container } = draw(
      row({
        head_summary: 'The summary',
        best_section: { heading: 'Results', snippet: 'x', page_id: 'pg_1', page_title: 'F' },
      }),
      false,
    )
    expect(container.textContent).toContain('The summary')
    expect(matched(container)).toBeNull()
    expect(titleLink()).toBe('https://reader.test/p/abc')
  })

  it('falls back to the summary for a row with no best section', () => {
    const { container } = draw(row({ head_summary: 'The summary' }), true)
    expect(container.textContent).toContain('The summary')
    expect(matched(container)).toBeNull()
  })

  it('does not build a Page link from an unsafe page id', () => {
    const r = row({ best_section: { heading: '', snippet: '', page_id: '../x', page_title: null } })
    expect(readerUrl(r, true)).toBe('https://reader.test/p/abc')
  })

  it('opens the artifact, not the Page, when the Page reader is off', () => {
    const { container } = draw(
      row({
        search_snippet: 'text',
        best_section: { heading: 'Results', snippet: 'x', page_id: 'pg_1', page_title: 'Finance' },
      }),
      true,
      false,
    )
    expect(titleLink()).toBe('https://reader.test/p/abc')
    expect(matched(container)).not.toBeNull()
  })

  it('tells a meaning ranking from a words-only one', () => {
    const { container, rerender } = render(<SearchModeBadge mode="semantic" />)
    expect(container.querySelector('[data-search-mode="semantic"]')).not.toBeNull()
    rerender(<SearchModeBadge mode="degraded" />)
    expect(container.querySelector('[data-search-mode="degraded"]')).not.toBeNull()
    expect(container.querySelector('[data-search-mode="semantic"]')).toBeNull()
  })

  it('says what a meaning search did and lists its steps on request', () => {
    const { container, rerender } = render(
      <SearchModeBadge
        mode="semantic"
        stats={{
          dimensions: 1024,
          candidates: 12,
          vectors_compared: 17000,
          compare_ms: 12.4,
          reread: 20,
        }}
      />,
    )
    expect(container.textContent).toContain(
      '17,000 vectors compared in 12 ms · top 20 re-read by AI',
    )
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    expect(screen.getByText('Your question became a vector of 1,024 numbers')).toBeTruthy()
    expect(screen.getByText('12 candidates from meaning and words combined')).toBeTruthy()
    expect(screen.getByText('Top 20 re-read by a second AI model')).toBeTruthy()
    rerender(
      <SearchModeBadge
        mode="semantic"
        stats={{ dimensions: 1024, candidates: 1, vectors_compared: 100, compare_ms: 0.4 }}
      />,
    )
    expect(container.textContent).toContain('100 vectors compared in under 1 ms')
  })

  it('leaves out the stages of a meaning search that did not run', () => {
    render(<SearchModeBadge mode="semantic" stats={{ dimensions: 1024, candidates: 1 }} />)
    expect(screen.queryByText(/compared|re-read/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { expanded: false }))
    expect(screen.queryByText(/compared|re-read/)).toBeNull()
  })
})
