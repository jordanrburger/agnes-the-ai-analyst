import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import type { Facet, FacetSelection } from './facets'
import { IndexPage } from './IndexPage'
import { IndexSection } from './IndexSection'
import { mergeFacets, sharedSection } from './sharedToolbar'

interface Pkg {
  id: string
  name: string
  category: string
}
interface Domain {
  id: string
  name: string
}

const PACKAGES: Pkg[] = [
  { id: 'p1', name: 'Revenue', category: 'Sales' },
  { id: 'p2', name: 'Churn', category: 'Product' },
  { id: 'p3', name: 'Pipeline', category: 'Sales' },
]
const DOMAINS: Domain[] = [{ id: 'd1', name: 'Onboarding' }]

const PKG_FACETS: Facet<Pkg>[] = [
  { key: 'cat', label: 'Category', values: (p) => [p.category] },
  { key: 'kind', label: 'Kind', values: () => ['Table'] },
]
const DOMAIN_FACETS: Facet<Domain>[] = [{ key: 'kind', label: 'Kind', values: () => ['Item'] }]

const MESSAGES = { loading: '', empty: '', failed: '' }
const query = <T,>(data: T[]) => ({ data, isPending: false, isError: false })

function Page({ initial = {} as FacetSelection }) {
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>(initial)
  return (
    <IndexPage
      header={{ title: 'Data' }}
      primaryAction={{
        label: 'New',
        menu: [
          { label: 'New package', href: '/new-package' },
          { label: 'New memory domain', href: '/new-domain' },
        ],
      }}
      secondaryAction={{ label: 'Suggest packages', href: '/suggest' }}
      sharedToolbar={{
        search: { label: 'Search everything', value: term, onChange: setTerm },
        facets: { label: 'Filter everything', selection, onChange: setSelection },
        sections: [
          sharedSection({
            id: 'packages',
            name: 'Packages',
            noun: 'package',
            rows: PACKAGES,
            facets: PKG_FACETS,
            searchText: (p) => p.name,
          }),
          sharedSection({
            id: 'domains',
            name: 'Memory domains',
            noun: 'domain',
            rows: DOMAINS,
            facets: DOMAIN_FACETS,
            searchText: (d) => d.name,
          }),
        ],
      }}
      sections={
        <>
          <IndexSection
            sectionId="packages"
            title="Packages"
            query={query(PACKAGES)}
            nothingFound="No packages match"
            body={{
              columns: [{ id: 'n', header: 'Name', cell: (r: Pkg) => r.name }],
              rowKey: (r) => r.id,
              messages: MESSAGES,
            }}
          />
          <IndexSection
            sectionId="domains"
            title="Memory domains"
            query={query(DOMAINS)}
            nothingFound="No memory domains match"
            body={{
              columns: [{ id: 'n', header: 'Name', cell: (r: Domain) => r.name }],
              rowKey: (r) => r.id,
              messages: MESSAGES,
            }}
          />
        </>
      }
    />
  )
}

const section = (name: string) =>
  screen.getByRole('button', { name: new RegExp(`^${name}`) }).closest('section') as HTMLElement

describe('IndexPage sections with a shared toolbar', () => {
  it('shows each kind as a foldable group row with its own table', async () => {
    render(<Page />)
    expect(screen.queryByRole('heading', { name: 'Packages' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('table')).toHaveLength(2)
    await userEvent.click(screen.getByRole('button', { name: /^Packages/ }))
    expect(screen.getByRole('button', { name: /^Packages/ })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(screen.queryByRole('cell', { name: 'Revenue' })).not.toBeInTheDocument()
    expect(screen.getByRole('cell', { name: 'Onboarding' })).toBeInTheDocument()
  })

  it('draws one toolbar and no per-section search', () => {
    render(<Page />)
    expect(screen.getAllByRole('searchbox')).toHaveLength(1)
    expect(screen.getAllByRole('button', { name: /^Filter/ })).toHaveLength(1)
  })

  it('searches every section and keeps a section with no match, with its count', async () => {
    render(<Page />)
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search everything' }), 'rev')
    expect(within(section('Packages')).getByText('1 of 3 packages')).toBeInTheDocument()
    expect(within(section('Packages')).getByRole('cell', { name: 'Revenue' })).toBeInTheDocument()
    expect(within(section('Memory domains')).getByText('0 of 1 domain')).toBeInTheDocument()
    expect(screen.getByText('No memory domains match')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Memory domains/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('shows plain counts when nothing is narrowed', () => {
    render(<Page />)
    expect(within(section('Packages')).getByText('3 packages')).toBeInTheDocument()
    expect(within(section('Memory domains')).getByText('1 domain')).toBeInTheDocument()
  })

  it('narrows only the sections that have the filtered category, and the chip names them', () => {
    render(<Page initial={{ cat: ['Sales'] }} />)
    expect(within(section('Packages')).getByText('2 of 3 packages')).toBeInTheDocument()
    expect(within(section('Memory domains')).getByText('1 domain')).toBeInTheDocument()
    expect(
      within(section('Memory domains')).getByRole('cell', { name: 'Onboarding' }),
    ).toBeVisible()
    expect(screen.getByText('Packages · Category:')).toBeInTheDocument()
  })

  it('names no section on a chip when every section has the category', () => {
    render(<Page initial={{ kind: ['Table'] }} />)
    expect(screen.getByText('Kind:')).toBeInTheDocument()
    expect(within(section('Packages')).getByText('3 packages')).toBeInTheDocument()
    expect(within(section('Memory domains')).getByText('0 of 1 domain')).toBeInTheDocument()
  })

  it('puts New with a menu and the secondary action in the page header', async () => {
    render(<Page />)
    const header = document.querySelector('.page-header__actions') as HTMLElement
    expect(within(header).getByRole('link', { name: 'Suggest packages' })).toHaveAttribute(
      'href',
      '/suggest',
    )
    await userEvent.click(within(header).getByRole('button', { name: 'New' }))
    expect(await screen.findByRole('menuitem', { name: 'New package' })).toHaveAttribute(
      'href',
      '/new-package',
    )
    expect(screen.getByRole('menuitem', { name: 'New memory domain' })).toHaveAttribute(
      'href',
      '/new-domain',
    )
  })

  it('leaves a section without a sectionId on its own toolbar', () => {
    render(
      <IndexSection
        title="Alone"
        query={query(PACKAGES)}
        search={{
          label: 'Search alone',
          value: '',
          onChange: () => {},
          server: true,
        }}
        body={{
          columns: [{ id: 'n', header: 'Name', cell: (r: Pkg) => r.name }],
          rowKey: (r) => r.id,
          messages: MESSAGES,
        }}
      />,
    )
    expect(screen.getByRole('searchbox', { name: 'Search alone' })).toBeInTheDocument()
  })
})

describe('mergeFacets', () => {
  it('shows a shared facet value by the display text of the section that knows it', () => {
    const owned = (id: string, names: Record<string, string>) =>
      sharedSection<{ owner: string }>({
        id,
        name: id,
        noun: id,
        rows: [],
        searchText: () => '',
        facets: [
          { key: 'owner', label: 'Owner', values: (r) => [r.owner], display: (v) => names[v] ?? v },
        ],
      })
    const { list } = mergeFacets([owned('a', { u1: 'Ada' }), owned('b', { u2: 'Bo' })])
    expect(['u1', 'u2', 'u3'].map(list[0]!.display!)).toEqual(['Ada', 'Bo', 'u3'])
  })
})
