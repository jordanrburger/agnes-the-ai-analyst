import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { StateView } from '.'
import {
  WORKSPACE_ATTENTION,
  WORKSPACE_HISTORY,
  WORKSPACE_ITEMS,
  WORKSPACE_SETUP,
  workspaceIndex,
  workspaceNav,
  type WorkspaceSettings,
} from './fixtures/settings'
import { SettingsOverview, type SettingsOverviewProps } from './SettingsOverview'

const DATA: WorkspaceSettings = { items: WORKSPACE_ITEMS }

function Page(props: Partial<SettingsOverviewProps<WorkspaceSettings>>) {
  return (
    <SettingsOverview<WorkspaceSettings>
      query={{ isPending: false, isError: false, data: DATA }}
      header={() => ({
        eyebrow: 'Admin',
        title: 'Workspace settings',
        subtitle: 'What needs attention, and every area of the workspace.',
      })}
      nav={() => workspaceNav('overview')}
      attention={() => WORKSPACE_ATTENTION}
      setup={() => WORKSPACE_SETUP}
      history={() => WORKSPACE_HISTORY}
      historyHref="/settings/history"
      search={{
        index: workspaceIndex,
        answers: (q) => (/who.*sign/i.test(q) ? ['access.domains'] : []),
      }}
      restart={() => ({
        pending: [{ key: 'look.retention', label: 'Keep activity for', areaName: 'Look & feel' }],
        canRestart: true,
        onRestart: fn(async () => 'Restarting. This takes about a minute.'),
      })}
      loading={<StateView state="loading" message="Loading settings…" />}
      failed={<StateView state="failed" message="Failed to load settings" />}
      {...props}
    />
  )
}

const meta = {
  title: 'Patterns/SettingsOverview',
  component: Page,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof Page>

export default meta
type Story = StoryObj<typeof meta>

export const Overview: Story = {}

export const AllGood: Story = {
  args: {
    attention: () => [],
    setup: () => WORKSPACE_SETUP.map((s) => ({ ...s, done: true })),
    restart: undefined,
  },
}

export const Ask: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByLabelText('Search settings'), 'who can sign in')
    await expect(await canvas.findByText('Best answer')).toBeInTheDocument()
  },
}

export const History: Story = {
  args: { mode: 'history' },
}

export const Loading: Story = {
  args: { query: { isPending: true, isError: false } },
}

export const ChecksFailed: Story = {
  args: { loadState: { checks: 'failed' }, setup: undefined },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('alert')).toHaveTextContent("Couldn't run the server checks")
    await expect(canvas.getByRole('link', { name: 'Restrict to your domain' })).toBeInTheDocument()
  },
}
