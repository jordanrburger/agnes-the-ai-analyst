import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { matchesAllTerms } from '../../patterns'
import {
  DOMAIN_COLUMNS,
  PACKAGE_ACTIONS_COLUMN,
  PACKAGE_COLUMNS,
  PACKAGE_FACETS,
  packageSearchText,
  shareReadout,
} from './columns'
import type { OverviewPackage } from './types'

const base: OverviewPackage = {
  id: 'pkg_0123456789ab',
  name: 'Revenue',
  description: 'Money in',
  category: 'Finance',
  table_count: 0,
  source_types: [],
  drilldown_url: '/admin/data-packages/pkg_0123456789ab',
  sharing: [],
}
const cell = (id: string, row: OverviewPackage) => {
  const col = PACKAGE_COLUMNS.find((c) => c.id === id)!
  return render(
    <table>
      <tbody>
        <tr>
          <td>{col.cell(row)}</td>
        </tr>
      </tbody>
    </table>,
  )
}
const facet = (key: string) => PACKAGE_FACETS.find((f) => f.key === key)!

describe('package columns', () => {
  it('links an empty package to table assignment', () => {
    cell('tables', base)
    expect(screen.getByRole('link', { name: /None/ }).getAttribute('href')).toBe(
      '/admin/tables?assign_to=pkg_0123456789ab',
    )
  })
  it('shows the count otherwise', () => {
    cell('tables', { ...base, table_count: 4 })
    expect(screen.getByText('4')).toBeTruthy()
  })
})

describe('table hooks', () => {
  it('carries the legacy column classes and header titles', () => {
    const by = (id: string) => PACKAGE_COLUMNS.find((c) => c.id === id)!
    expect(PACKAGE_COLUMNS.map((c) => c.col?.className)).toEqual([
      'adp-col--pkg',
      'adp-col--tables',
      'adp-col--cat',
      'adp-col--shared',
    ])
    expect(by('cat').headClassName).toBe('adp-cell--cat')
    expect(by('cat').className).toBe('adp-cell--cat')
    expect(by('tables').headTitle).toBe(
      'Tables assigned to this package — a package with none delivers nothing',
    )
    expect(PACKAGE_ACTIONS_COLUMN).toEqual({
      className: 'adp-cell--act',
      headClassName: 'adp-cell--act',
      col: { className: 'adp-col--act' },
    })
    expect(DOMAIN_COLUMNS.map((c) => c.col?.width)).toEqual(['52%', '14%', '34%'])
  })
})

describe('share readout', () => {
  it('names one group, counts several, says Not shared for none', () => {
    const s = (n: string, r: 'required' | 'available' = 'available') => ({
      grant_id: n,
      group_id: n,
      group_name: n,
      requirement: r,
    })
    expect(render(<>{shareReadout([])}</>).container.textContent).toContain('Not shared')
    expect(render(<>{shareReadout([s('Finance')])}</>).container.textContent).toContain('Finance')
    expect(render(<>{shareReadout([s('a'), s('b')])}</>).container.textContent).toContain(
      '2 groups',
    )
  })
})

describe('package facets', () => {
  it('derives sharing, contents, tier set and category', () => {
    const row = {
      ...base,
      sharing: [
        { grant_id: '1', group_id: 'g1', group_name: 'A', requirement: 'required' as const },
        { grant_id: '2', group_id: 'g2', group_name: 'B', requirement: 'available' as const },
      ],
    }
    expect(facet('shared').values(row)).toEqual(['Shared'])
    expect(facet('contents').values(base)).toEqual(['Empty'])
    expect(facet('tier').values(row)).toEqual(['Automatic', 'Optional'])
    expect(facet('tier').values(base)).toEqual([])
    expect(facet('cat').values({ ...base, category: null })).toEqual([])
  })
  it('searches name, description and category', () => {
    expect(matchesAllTerms(packageSearchText(base), 'money')).toBe(true)
    expect(matchesAllTerms(packageSearchText(base), 'finance')).toBe(true)
    expect(matchesAllTerms(packageSearchText(base), 'churn')).toBe(false)
  })
})
