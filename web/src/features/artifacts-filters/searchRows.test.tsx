import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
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

describe('search rows', () => {
  it('shows the matched Page and section, the snippet with its mark, and opens the Page', () => {
    const { container } = draw(
      row({
        search_snippet: 'Revenue <mark>grew</mark> fast',
        best_section: { heading: 'Results', snippet: 'x', page_id: 'pg_1', page_title: 'Finance' },
      }),
      true,
    )
    expect(screen.getByText('Finance · Results')).toBeTruthy()
    expect(container.querySelector('mark')?.textContent).toBe('grew')
    expect(screen.getByRole('link', { name: /Quarterly review/ }).getAttribute('href')).toBe(
      'https://reader.test/p/abc/pages/pg_1',
    )
  })

  it('shows the heading alone for the home document and keeps its link', () => {
    draw(
      row({
        search_snippet: 'text',
        best_section: { heading: 'Intro', snippet: 'x', page_id: null, page_title: null },
      }),
      true,
    )
    expect(screen.getByText('Intro')).toBeTruthy()
    expect(readerUrl(row({}), true)).toBe('https://reader.test/p/abc')
  })

  it('looks as before without a search mode', () => {
    const { container } = draw(
      row({
        head_summary: 'The summary',
        best_section: { heading: 'Results', snippet: 'x', page_id: 'pg_1', page_title: 'F' },
      }),
      false,
    )
    expect(screen.getByText('The summary')).toBeTruthy()
    expect(container.querySelector('[data-matched-section]')).toBeNull()
    expect(
      readerUrl(
        row({ best_section: { heading: '', snippet: '', page_id: 'p', page_title: null } }),
      ),
    ).toBe('https://reader.test/p/abc')
  })

  it('falls back to the summary for a row with no best section', () => {
    draw(row({ head_summary: 'The summary' }), true)
    expect(screen.getByText('The summary')).toBeTruthy()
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
    expect(screen.getByRole('link', { name: /Quarterly review/ }).getAttribute('href')).toBe(
      'https://reader.test/p/abc',
    )
    expect(container.querySelector('[data-matched-section]')?.textContent).toBe('Finance · Results')
  })

  it('names the mode, and warns when only words ranked the results', () => {
    const { rerender } = render(<SearchModeBadge mode="semantic" />)
    expect(screen.getByText('Ranked by meaning')).toBeTruthy()
    rerender(<SearchModeBadge mode="degraded" />)
    expect(screen.getByText('Ranked by words only')).toBeTruthy()
    expect(screen.getByText('Meaning search is unavailable right now.')).toBeTruthy()
  })
})
