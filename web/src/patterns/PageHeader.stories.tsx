import { Badge, Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { PageHeader } from './PageHeader'
import { PaneHostContext } from './PaneHost'
import { TagChip } from './ResourceMarks'

const meta = {
  title: 'Patterns/PageHeader',
  component: PageHeader,
  parameters: { sheet: true },
  args: {
    eyebrow: 'Admin',
    title: 'Data packages',
    subtitle: 'Bundles of tables granted to groups as one unit.',
  },
} satisfies Meta<typeof PageHeader>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithTopicTags: Story = {
  args: {
    eyebrow: undefined,
    kind: 'page',
    title: 'Q3 revenue review',
    subtitle: 'Owned by Dana · Current version v3',
    tags: (
      <>
        {['revenue', 'quarterly review', 'finance'].map((topic) => (
          <TagChip
            key={topic}
            onSelect={() => undefined}
            selectLabel={`Show artifacts tagged ${topic}`}
          >
            {topic}
          </TagChip>
        ))}
      </>
    ),
  },
}

export const WithBackAndActions: Story = {
  args: {
    back: { href: '#', label: 'All packages' },
    actions: <Button>New package</Button>,
  },
}

export const TitleOnly: Story = {
  args: { eyebrow: undefined, subtitle: undefined },
}

export const LongUnbrokenTitleOnPhone: Story = {
  args: {
    title: 'Technology_due_diligence_scoring_rubric_with_weights_and_red_flags_FINAL_v7',
    actions: <Button>New package</Button>,
  },
  decorators: [
    (Story) => (
      <div style={{ width: 375 }}>
        <Story />
      </div>
    ),
  ],
}

export const LongTitleWithPrimaryActionInNarrowContainer: Story = {
  args: {
    title: 'Quarterly customer success review for the enterprise accounts team',
    primaryAction: <Button>Done</Button>,
  },
  decorators: [
    (Story) => (
      <div style={{ width: 600 }}>
        <Story />
      </div>
    ),
  ],
}

const COVER =
  'data:image/svg+xml,' +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="240"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="cornflowerblue"/><stop offset="1" stop-color="mediumpurple"/></linearGradient></defs><rect width="480" height="240" fill="url(#g)"/></svg>',
  )

export const WithCoverAndBadges: Story = {
  args: {
    eyebrow: 'Marketplace',
    title: 'Revenue analytics',
    subtitle: 'Skills and agents for revenue reporting.',
    back: { href: '#', label: 'Marketplace' },
    media: { name: 'Revenue analytics', src: COVER },
    badges: (
      <>
        <Badge color="blue">Organization</Badge>
        <Badge color="purple">Plugin</Badge>
        <Badge variant="pill" color="gray-inverse">
          Finance
        </Badge>
        <Badge variant="pill" color="gray-inverse">
          v1.4.0
        </Badge>
        <Badge variant="pill" color="gray-inverse">
          Updated 3 days ago
        </Badge>
      </>
    ),
    actions: <Button>Install</Button>,
  },
}

export const MonogramFallback: Story = {
  args: {
    eyebrow: 'Flea market',
    title: 'Churn forecast',
    subtitle: undefined,
    media: { name: 'Churn forecast', seed: 'flea-churn', src: '/missing-cover.png' },
    badges: (
      <>
        <Badge color="gray-darker">Community</Badge>
        <Badge color="purple">Agent template</Badge>
      </>
    ),
  },
}

export const ServiceLogoOnContrastPlate: Story = {
  args: {
    title: 'GitHub',
    subtitle: 'Dev tools',
    media: { name: 'GitHub', src: '/static/icons/mcp/github.svg', seed: 'github', shape: 'logo' },
  },
}

export const PaleServiceLogoOnContrastPlate: Story = {
  args: {
    title: 'Intercom',
    subtitle: 'Support',
    media: {
      name: 'Intercom',
      src: '/static/icons/mcp/intercom.svg',
      seed: 'intercom',
      shape: 'logo',
    },
  },
}

export const AvatarWithInitials: Story = {
  args: {
    eyebrow: 'Profile',
    title: 'Ada Lovelace',
    subtitle: 'ada@example.com',
    media: { name: 'Ada Lovelace', shape: 'avatar' },
  },
}

export const BadgesOnPhone: Story = {
  args: WithCoverAndBadges.args,
  decorators: LongUnbrokenTitleOnPhone.decorators,
}

export const HostedInAPane: Story = {
  args: { actions: <Button>New package</Button> },
  decorators: [
    (Story) => (
      <PaneHostContext.Provider value={{ element: null }}>
        <Story />
      </PaneHostContext.Provider>
    ),
  ],
}

export const KindTileAndFacts: Story = {
  args: {
    eyebrow: 'Data package',
    title: 'Sales orders',
    subtitle: 'Orders, line items and refunds for the sales team.',
    back: { href: '#', label: 'All data packages' },
    kind: 'data',
    facts: [
      { label: 'Tables', value: '4' },
      { label: 'Size', value: '312.4 MB' },
      { label: 'Updated', value: 'Today', hint: 'Sep 20, 2026' },
      { label: 'Owner', value: 'Jane Doe', hint: 'Revenue Operations' },
    ],
    status: {
      label: 'Not downloaded',
      tone: 'draft',
      hint: 'Download it to query it on your laptop.',
    },
    secondaryAction: <Button variant="secondary">Ask Agnes</Button>,
    primaryAction: <Button>Download locally</Button>,
    menu: [
      { label: 'Manage in Admin', href: '#manage' },
      { label: 'Delete package', onSelect: () => {}, danger: true },
    ],
  },
}

export const KindTileAndFactsOnPhone: Story = {
  args: KindTileAndFacts.args,
  decorators: LongUnbrokenTitleOnPhone.decorators,
}

export const BackTrail: Story = {
  args: {
    eyebrow: 'File',
    title: 'plan.pdf',
    subtitle: 'One file in the Q3 reports collection, with its own sharing.',
    back: { href: '#collection', label: 'Q3 reports' },
    crumbs: [{ href: '#library', label: 'Library' }],
    kind: 'doc',
  },
}
