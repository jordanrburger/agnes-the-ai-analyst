import { useRouter, useRouterState } from '@tanstack/react-router'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useCallback } from 'react'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { IndexPage } from '..'
import { DATASET_FACETS, DATASETS, formatRows, type Dataset } from '../fixtures/catalog'
import { loaded } from '../fixtures/archetypes'
import { RecipeRouter } from '../fixtures/recipes'
import { listSearch, useListState, type ListSearch } from '../listState'
import { stringifySearch } from '../../searchParams'

function useUrlListState() {
  const router = useRouter()
  const raw = useRouterState({ select: (state) => state.location.search })
  const search = listSearch(raw as Record<string, unknown>)
  const update = useCallback(
    (patch: ListSearch) => {
      const { pathname, search: current } = router.state.location
      const next: Record<string, unknown> = { ...current, ...patch }
      for (const key of Object.keys(patch))
        if (patch[key as keyof ListSearch] === undefined) delete next[key]
      void router.navigate({
        href: `${pathname}${stringifySearch(next)}`,
        replace: true,
        resetScroll: false,
      })
    },
    [router],
  )
  return useListState(search, update)
}

function FilteredListPage({ rows }: { rows: Dataset[] }) {
  const { term, setTerm, selection, setSelection } = useUrlListState()
  return (
    <IndexPage<Dataset>
      header={{ title: 'Datasets', count: 'auto' }}
      primaryAction={{ label: 'Add dataset', onClick: () => undefined }}
      query={loaded(rows)}
      search={{
        label: 'Search datasets',
        placeholder: 'Search datasets',
        value: term,
        onChange: setTerm,
        searchText: (d) => [d.name, d.owner, d.domain],
      }}
      facets={{
        label: 'Filter datasets',
        list: DATASET_FACETS,
        selection,
        onChange: setSelection,
        noun: 'dataset',
      }}
      body={{
        columns: [
          { id: 'name', header: 'Name', cell: (d: Dataset) => d.name },
          { id: 'domain', header: 'Domain', cell: (d: Dataset) => d.domain },
          { id: 'owner', header: 'Owner', cell: (d: Dataset) => d.owner, compact: 'hide' },
          {
            id: 'rows',
            header: 'Rows',
            className: 'num',
            headClassName: 'num',
            cell: (d: Dataset) => formatRows(d.rows),
            compact: 'hide',
          },
        ],
        rowKey: (d) => d.id,
        messages: {
          loading: 'Loading datasets',
          empty: {
            title: 'No datasets yet',
            message: 'Datasets appear here once a source syncs. Add the first one to start.',
          },
        },
      }}
    />
  )
}

function FilteredList({ at = '/', rows = DATASETS }: { at?: string; rows?: Dataset[] }) {
  return (
    <RecipeRouter at={at}>
      <FilteredListPage rows={rows} />
    </RecipeRouter>
  )
}

const meta = {
  title: 'Recipes/List with a filter',
  component: FilteredList,
  parameters: {
    layout: 'fullscreen',
    sheet: true,
    docs: {
      description: {
        component:
          'A list people search and narrow: `IndexPage` with `search` and `facets`, its search term and filters kept in the address by `useListState` and `listSearch` from `patterns/listState` (`?q=` and `?f=`). The pattern draws the toolbar, the applied chips, the "N of M" count, the empty state with the page’s primary action and "nothing matches" with Clear (D63). A single-list `IndexPage` still shows its toolbar over the empty state, a known gap (D24). Never a page’s own filter bar, a hand-written match, or list state held only in React state.',
      },
    },
  },
} satisfies Meta<typeof FilteredList>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByRole('searchbox', { name: 'Search datasets' }), 'orders')
    await waitFor(() =>
      expect(canvas.queryByRole('row', { name: /Marketing analytics/ })).toBeNull(),
    )
    await expect(canvas.getByRole('row', { name: /Sales orders/ })).toBeVisible()
  },
}

export const FilteredFromTheAddress: Story = {
  args: { at: `/${stringifySearch({ f: { domain: ['Sales'] } })}` },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByRole('button', { name: /Domain/ })).toBeVisible()
    await expect(canvas.queryByRole('row', { name: /Marketing analytics/ })).toBeNull()
  },
}

export const NothingMatches: Story = {
  args: { at: `/${stringifySearch({ q: 'zebra' })}` },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText(/Nothing matches/)).toBeVisible()
  },
}

export const Empty: Story = {
  args: { rows: [] },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByText('No datasets yet')).toBeVisible()
  },
}
