import { useRouterState } from '@tanstack/react-router'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, userEvent, within } from 'storybook/test'
import {
  DetailPage,
  FactList,
  IndexBody,
  Timestamp,
  UrlTabs,
  type Column,
  type DetailSection,
} from '..'
import {
  loaded,
  PACKAGE_DETAIL,
  type PackageDetail,
  type PackageTable,
} from '../fixtures/archetypes'
import { RecipeRouter } from '../fixtures/recipes'

const TABS = [
  { id: 'overview', title: 'Overview', content: null },
  { id: 'tables', title: 'Tables', content: null },
  { id: 'access', title: 'Access', content: null },
]

const TABLE_COLUMNS: Column<PackageTable>[] = [
  { id: 'name', header: 'Table', cell: (t) => t.name },
  { id: 'mode', header: 'Mode', cell: (t) => t.mode },
]

const sectionsOf = (pkg: PackageDetail, tab: string): DetailSection[] =>
  [
    {
      view: 'overview',
      id: 'about',
      title: 'About',
      body: (
        <FactList
          facts={[
            { label: 'Owner', value: pkg.owner },
            { label: 'Created', value: <Timestamp value={pkg.createdAt} dateOnly /> },
          ]}
        />
      ),
    },
    {
      view: 'tables',
      id: 'tables',
      title: 'Tables',
      body: (
        <IndexBody<PackageTable>
          columns={TABLE_COLUMNS}
          rows={pkg.tables}
          rowKey={(t) => t.name}
          state={pkg.tables.length === 0 ? 'empty' : 'ready'}
          messages={{ loading: 'Loading tables', empty: 'No tables in this package yet.' }}
        />
      ),
    },
    {
      view: 'access',
      id: 'groups',
      title: 'Groups',
      body: <FactList facts={pkg.groups.map((group) => ({ label: group, value: 'Can query' }))} />,
    },
  ].map(({ view, ...section }) => ({ ...section, hidden: view !== tab }))

function DetailWithTabsPage() {
  const tab = useRouterState({
    select: (state) => String((state.location.search as Record<string, unknown>).tab ?? ''),
  })
  const active = TABS.some((t) => t.id === tab) ? tab : 'overview'
  return (
    <DetailPage<PackageDetail>
      query={loaded(PACKAGE_DETAIL)}
      header={(pkg) => ({ title: pkg.name, subtitle: pkg.description })}
      notes={() => <UrlTabs label="Package" source={{ param: 'tab' }} tabs={TABS} />}
      sections={(pkg) => sectionsOf(pkg, active)}
      loading="Loading package"
      notFound="This package does not exist."
    />
  )
}

function DetailWithTabs({ at = '/' }: { at?: string }) {
  return (
    <RecipeRouter at={at}>
      <DetailWithTabsPage />
    </RecipeRouter>
  )
}

const meta = {
  title: 'Recipes/Detail page with tabs',
  component: DetailWithTabs,
  parameters: {
    layout: 'fullscreen',
    sheet: true,
    docs: {
      description: {
        component:
          'One record split into tabs: `DetailPage` with `UrlTabs` in `notes` (`?tab=`), and every section kept with `hidden` set when it belongs to another tab, so a link or a reload opens the same tab and Back returns to the last one (D26). Never tab state held only in React, a second header per tab, or a hand-built tab strip. Tabs between sibling pages are `SectionTabs`; a form split into tabs is `FormPage` `tabs`.',
      },
    },
  },
} satisfies Meta<typeof DetailWithTabs>

export default meta
type Story = StoryObj<typeof meta>

export const Overview: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('tab', { name: 'Tables' }))
    await expect(await canvas.findByRole('cell', { name: 'order_items' })).toBeVisible()
  },
}

export const OpenedOnATab: Story = {
  args: { at: '/?tab=access' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('tab', { name: 'Access' })).toHaveAttribute(
      'aria-selected',
      'true',
    )
    await expect(canvas.getByText('Finance')).toBeVisible()
  },
}
