import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, within } from 'storybook/test'
import { SideNav, SideNavPage, SideNavSkeleton, type SideNavItem } from './SideNavPage'

const ITEMS: SideNavItem[] = [
  {
    id: 'overview',
    label: 'Overview',
    href: '/settings',
    count: 3,
    countLabel: 'things need attention',
  },
  { id: 'access', label: 'Sign-in & access', href: '/settings/access', separated: true },
  { id: 'ai', label: 'AI', href: '/settings/ai', count: 1, countLabel: 'thing needs attention' },
  { id: 'chat', label: 'Chat', href: '/settings/chat' },
  { id: 'costs', label: 'Costs & limits', href: '/settings/costs' },
  { id: 'look', label: 'Look & feel', href: '/settings/look' },
  { id: 'server', label: 'Server & operations', href: '/settings/server', separated: true },
  { id: 'history', label: 'Change history', href: '/settings/history', separated: true },
]

const RULES = [
  [
    'Use it for',
    'A large surface split into a handful of sections that people move between: settings areas, an admin console, a project with several pages. Not for one long page (use a table of contents) or two or three views of the same thing (use SectionTabs).',
  ],
  [
    'The column is chrome',
    'It runs the full height of the window, sits flush against the main menu and below any top bar, and never scrolls with the content. If it holds more items than fit, it scrolls on its own.',
  ],
  [
    'The footer belongs to the content',
    'While the page is shown, the site footer moves into the content column, so nothing below the column can drag it up. It goes back when you leave the page.',
  ],
  [
    'Items',
    'Each item is one page with its own address. Mark the current one; show a count only for things that need a look (amber), never for plain totals. Separate groups with a hairline, not headings.',
  ],
  [
    'Phones',
    'Below 860px the column becomes one dropdown at the top of the page and the content takes the full width.',
  ],
  [
    'Keep it short',
    'Up to about a dozen items with one-to-three-word labels. More than that needs a different structure, not a longer list.',
  ],
] as const

function Demo({ current = 'chat', long = false }: { current?: string; long?: boolean }) {
  return (
    <SideNavPage nav={<SideNav title="Workspace settings" items={ITEMS} current={current} />}>
      <h1 style={{ margin: '0 0 8px', fontSize: 24 }}>Page with a secondary sidebar</h1>
      <p style={{ margin: '0 0 24px', maxWidth: '65ch', color: 'var(--ds-text-secondary)' }}>
        SideNavPage puts a column of sections next to the page content. Scroll this page: the column
        stays where it is.
      </p>
      <dl style={{ display: 'grid', gap: 16, margin: 0, maxWidth: '72ch' }}>
        {RULES.map(([term, text]) => (
          <div key={term}>
            <dt style={{ fontWeight: 600 }}>{term}</dt>
            <dd style={{ margin: '4px 0 0', color: 'var(--ds-text-secondary)' }}>{text}</dd>
          </div>
        ))}
      </dl>
      {long &&
        Array.from({ length: 30 }, (_, i) => (
          <p key={i} style={{ margin: '16px 0 0', color: 'var(--ds-text-secondary)' }}>
            Section content {i + 1}. The column keeps its place while this scrolls.
          </p>
        ))}
    </SideNavPage>
  )
}

const meta = {
  title: 'Patterns/SideNavPage',
  component: Demo,
  parameters: {
    layout: 'fullscreen',
    docs: {
      description: {
        component:
          'A page with a secondary sidebar. The column is part of the app chrome: full height, flush with the main menu, never scrolling with the content; the site footer moves into the content column. Use SideNav for the column.',
      },
    },
  },
} satisfies Meta<typeof Demo>

export default meta
type Story = StoryObj<typeof meta>

export const HowItWorks: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const nav = canvas.getByRole('navigation', { name: 'Workspace settings' })
    await expect(within(nav).getByRole('link', { name: /Chat/ })).toHaveAttribute(
      'aria-current',
      'page',
    )
  },
}

export const LongPage: Story = { args: { long: true } }

export const OnOverview: Story = { args: { current: 'overview' } }

export const Loading: Story = {
  render: () => (
    <SideNavPage nav={<SideNavSkeleton />}>
      <p>The column keeps its place while the page behind it loads.</p>
    </SideNavPage>
  ),
}
