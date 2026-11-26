import type { Meta, StoryObj } from '@storybook/react-vite'
import { HOME_SHAPE_KEY, HOME_SIZES_KEY } from './homeShape'
import { PageSkeleton, SkeletonBlock, SkeletonCards, SkeletonRows } from './PageSkeleton'

const meta = {
  title: 'Patterns/PageSkeleton',
  component: PageSkeleton,
  parameters: {
    layout: 'padded',
    docs: {
      description: {
        component:
          'The one loading state for a page. The shell draws the `page` kind before the bundle runs, the router draws it while a page’s code loads, and each archetype draws its own kind while its query is pending: `IndexPage` keeps its real header and toolbar and fills the table (`SkeletonRows`) or card grid (`SkeletonCards`); `DetailPage`, `FormPage` and `ProseView` draw `detail`, `form` and `prose`. `single` drops the detail aside for a `wide` page, and `nav` reserves a `ProseView` sibling-nav column, so the skeleton sits where the loaded page will. A page never renders a spinner or a “Loading…” card for its first load; the `loading` text it passes is what a screen reader announces.',
      },
    },
  },
  args: { kind: 'page', label: 'Loading…' },
} satisfies Meta<typeof PageSkeleton>

export default meta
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
  beforeEach: () => {
    window.localStorage.setItem(
      HOME_SHAPE_KEY,
      JSON.stringify({
        kind: 'start',
        lead: ['numbers'],
        steps: ['ask', 'agent', 'pin'],
        user: 'storybook',
      }),
    )
    window.localStorage.setItem(HOME_SIZES_KEY, JSON.stringify({ 'numbers:cells': 2 }))
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ user: { id: 'storybook' } })
    document.body.append(bootstrap)
    return () => {
      bootstrap.remove()
      window.localStorage.removeItem(HOME_SHAPE_KEY)
      window.localStorage.removeItem(HOME_SIZES_KEY)
    }
  },
}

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
