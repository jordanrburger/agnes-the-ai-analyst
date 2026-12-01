import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { StateView } from '.'
import { ConnectionCard } from './ConnectionCard'
import {
  MODEL_ITEMS,
  TOOL_ITEMS,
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
        title:
          area === 'access' ? 'Sign-in & access' : area === 'models' ? 'Models' : 'Look & feel',
        subtitle:
          area === 'access'
            ? 'Who can sign in and how.'
            : area === 'models'
              ? 'Which model each use runs on.'
              : 'Name, menu and limits.',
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

export const RepairStoredValue: Story = {
  args: {
    area: 'access',
    query: {
      isPending: false,
      isError: false,
      data: {
        items: WORKSPACE_ITEMS.map((item) =>
          item.key === 'access.methods'
            ? {
                ...item,
                warning: 'The saved value is invalid. The choices shown are the ones in use.',
                repairLabel: 'Keep these sign-in methods',
              }
            : item,
        ),
      },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const choice = canvas.getByRole('checkbox', { name: 'Google' })
    await expect(choice).toBeChecked()
    await userEvent.click(canvas.getByRole('button', { name: 'Keep these sign-in methods' }))
    await expect(choice).toBeChecked()
    await userEvent.click(canvas.getByRole('button', { name: 'Review and save' }))
    const page = within(canvasElement.ownerDocument.body)
    const review = within(await page.findByRole('dialog', { name: 'Review 1 change' }))
    const before = review.getByRole('deletion')
    const after = review.getByRole('insertion')
    await expect(before.textContent?.trim()).toBeTruthy()
    await expect(before.textContent?.trim()).not.toBe(after.textContent?.trim())
    await expect(after).toHaveTextContent('Google')
  },
}

export const RemoveStoredSetting: Story = {
  args: {
    notices: (_, revealSetting) => [
      {
        id: 'legacy-subtitle',
        tone: 'warn',
        title: '1 stored setting needs review.',
        action: {
          label: 'Review stored settings',
          onClick: () => revealSetting('instance.legacy_subtitle'),
        },
      },
    ],
    query: {
      isPending: false,
      isError: false,
      data: {
        items: [
          ...WORKSPACE_ITEMS,
          {
            key: 'instance.legacy_subtitle',
            area: 'look',
            group: 'Stored settings to remove',
            label: 'instance.legacy_subtitle',
            tier: 'advanced',
            kind: 'readonly',
            value: 'Unknown setting',
            defaultValue: null,
            source: 'changed',
            effect: 'live',
            removeOnly: true,
          },
        ],
      },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const reveal = canvas.getByRole('button', { name: 'Review stored settings' })
    await userEvent.click(reveal)
    await expect(
      await canvas.findByRole('button', { name: 'Remove instance.legacy_subtitle' }),
    ).toBeInTheDocument()
    await userEvent.click(canvas.getByText('Stored settings to remove'))
    await userEvent.click(reveal)
    await userEvent.click(
      await canvas.findByRole('button', { name: 'Remove instance.legacy_subtitle' }),
    )
    await expect(canvas.getByText('Removed on save')).toBeInTheDocument()
    await userEvent.click(canvas.getByRole('button', { name: 'Review and save' }))
    const page = within(canvasElement.ownerDocument.body)
    const review = within(await page.findByRole('dialog', { name: 'Review 1 change' }))
    await expect(review.getByText('instance.legacy_subtitle')).toBeInTheDocument()
    await expect(review.getByText('Removed')).toBeInTheDocument()
  },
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

export const PickOnlyOptions: Story = {
  args: {
    area: 'models',
    query: {
      isPending: false,
      isError: false,
      data: { items: [...WORKSPACE_ITEMS, ...MODEL_ITEMS] },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.queryByPlaceholderText('Or type another model name')).toBeNull()
    await expect(canvas.getByRole('radio', { name: /gpt-5-mini/ })).toBeDisabled()
  },
}

export const PickFromOptions: Story = {
  args: {
    area: 'access',
    query: {
      isPending: false,
      isError: false,
      data: { items: [...WORKSPACE_ITEMS, ...TOOL_ITEMS] },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const picker = await canvas.findByRole('combobox', { name: 'Tools the agent may use' })
    await userEvent.click(picker)
    await userEvent.type(picker, 'sql')
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(await body.findByRole('option', { name: /query/ }))
    await expect(canvas.getByText('query')).toBeInTheDocument()
  },
}

export const Loading: Story = {
  args: { query: { isPending: true, isError: false } },
}
