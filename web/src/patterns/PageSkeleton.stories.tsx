import type { Meta, StoryObj } from '@storybook/react-vite'
import { useLayoutEffect, useRef, type ReactNode } from 'react'
import {
  PageSkeleton,
  SkeletonBlock,
  SkeletonCards,
  SkeletonRows,
  SkeletonShape,
  SkeletonText,
} from './PageSkeleton'

const meta = {
  title: 'Patterns/PageSkeleton',
  component: PageSkeleton,
  parameters: {
    layout: 'padded',
    docs: {
      description: {
        component:
          'The one loading state for a page. The shell draws the `page` kind before the bundle runs, the router draws it while a page’s code loads, and each archetype draws its own kind while its query is pending: `IndexPage` keeps its real header and toolbar and fills the table (`SkeletonRows`) or card grid (`SkeletonCards`); `DetailPage`, `FormPage` and `ProseView` draw `detail`, `form` and `prose`; `ViewerPage` draws `viewer`, its 48px bar over an empty canvas, so the bar and the document land where the skeleton stood. `single` drops the detail aside for a `wide` page, and `nav` reserves a `ProseView` sibling-nav column, so the skeleton sits where the loaded page will. A page never renders a spinner or a “Loading…” card for its first load; the `loading` text it passes is what a screen reader announces.',
      },
    },
  },
  args: { kind: 'page', label: 'Loading…' },
} satisfies Meta<typeof PageSkeleton>

export default meta

function RememberedStartHere({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const home = ref.current?.querySelector<HTMLElement>('.page-skeleton__home--classic')
    if (!home) return
    Object.assign(home.dataset, { shape: 'start', tiles: '3', lead: 'numbers', cells: '2' })
  })
  return <div ref={ref}>{children}</div>
}
type Story = StoryObj<typeof meta>

export const Page: Story = {}

export const Index: Story = { args: { kind: 'index' } }

export const Detail: Story = { args: { kind: 'detail', label: 'Loading data package…' } }

export const DetailSingle: Story = {
  args: { kind: 'detail', single: true, label: 'Loading your profile…' },
}

export const Home: Story = { args: { kind: 'home', label: 'Loading Home…' } }

export const HomeClassic: Story = { args: { kind: 'home', classic: true, label: 'Loading Home…' } }

export const HomeClassicStartHere: Story = {
  args: { kind: 'home', classic: true, label: 'Loading Home…' },
  parameters: {
    docs: {
      description: {
        story:
          'The classic Home skeleton when the last visit ended on Start here (remembered in `agnes.home.last`): the Start here column with its tiles, and the section that sat above it. The shell sets the same attributes with an inline script before first paint, so the first frame matches the page the person gets. Its sizes mirror `StartHere`, so a change there changes this too.',
      },
    },
  },
  decorators: [
    (Story) => (
      <RememberedStartHere>
        <Story />
      </RememberedStartHere>
    ),
  ],
}

export const Viewer: Story = { args: { kind: 'viewer', label: 'Loading artifact…' } }

export const Form: Story = { args: { kind: 'form', label: 'Loading settings…' } }

export const Prose: Story = { args: { kind: 'prose', label: 'Loading guide…' } }

export const ProseWithNav: Story = {
  args: { kind: 'prose', nav: true, label: 'Loading documentation…' },
}

export const TableRows: Story = {
  render: () => (
    <div className="data-table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            <th>Name</th>
            <th>Owner</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          <SkeletonRows columns={3} label="Loading data packages…" />
        </tbody>
      </table>
    </div>
  ),
}

export const Block: Story = {
  render: () => <SkeletonBlock label="Loading who has access…" />,
}

export const Cards: Story = {
  render: () => <SkeletonCards label="Loading design systems…" />,
}

export const Shapes: Story = {
  render: () => (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, maxWidth: 320 }}>
      <SkeletonShape size="avatar" round />
      <div style={{ display: 'flex', flexDirection: 'column', flex: 1, fontSize: 14 }}>
        <SkeletonText width={60} size="title" />
        <SkeletonText width={80} />
      </div>
    </div>
  ),
}
