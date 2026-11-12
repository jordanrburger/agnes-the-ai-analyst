import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { StateView } from '.'
import { ConnectionCard } from './ConnectionCard'
import {
  UPLOAD_ITEMS,
  WORKSPACE_ITEMS,
  workspaceIndex,
  workspaceNav,
  type WorkspaceSettings,
} from './fixtures/settings'
import { SectionCard } from './SectionCard'
import { SettingsArea, type SettingsAreaProps } from './SettingsArea'

const DATA: WorkspaceSettings = { items: WORKSPACE_ITEMS }

function Page(props: Partial<SettingsAreaProps<WorkspaceSettings>> & { area?: string }) {
  const { area = 'look', ...rest } = props
  return (
    <SettingsArea<WorkspaceSettings>
      query={{ isPending: false, isError: false, data: DATA }}
      header={() => ({
        eyebrow: 'Workspace settings',
        title: area === 'access' ? 'Sign-in & access' : 'Look & feel',
        subtitle: area === 'access' ? 'Who can sign in and how.' : 'Name, menu and limits.',
      })}
      nav={() => workspaceNav(area)}
      settings={(d) => d.items.filter((i) => i.area === area)}
      search={{ index: workspaceIndex }}
      historyHref={`/settings/history?area=${area}`}
      consequence={(c) =>
        c.item.key === 'access.domains'
          ? 'People whose email domain is not listed can no longer sign in.'
          : undefined
      }
      onSave={fn(async () => 'Saved.')}
      loading={<StateView state="loading" message="Loading settings…" />}
      failed={<StateView state="failed" message="Failed to load settings" />}
      {...rest}
    />
  )
}

const meta = {
  title: 'Patterns/SettingsArea',
  component: Page,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof Page>

export default meta
type Story = StoryObj<typeof meta>

export const Area: Story = {}

export const Access: Story = {
  args: { area: 'access' },
}

export const Review: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const name = canvas.getByLabelText('Instance name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Acme Data')
    await userEvent.click(canvas.getByRole('button', { name: 'Review and save' }))
    const page = within(canvasElement.ownerDocument.body)
    await expect(await page.findByRole('dialog', { name: 'Review 1 change' })).toBeInTheDocument()
  },
}

export const Uploads: Story = {
  args: {
    query: {
      isPending: false,
      isError: false,
      data: { items: [...WORKSPACE_ITEMS, ...UPLOAD_ITEMS] },
    },
  },
}

export const ConnectionsFirst: Story = {
  args: {
    connectionsFirst: true,
    connections: () => (
      <SectionCard id="connections" title="Services" meta="What this area connects to">
        <ConnectionCard
          id="card-mail"
          title="Mail service"
          about="Sends invitations and alerts."
          status={{ tone: 'ok', text: 'Working' }}
        />
      </SectionCard>
    ),
  },
}

export const Loading: Story = {
  args: { query: { isPending: true, isError: false } },
}
