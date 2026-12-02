import { Button } from '@keboola/design'
import { PlugIcon } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import {
  SetupCard,
  SetupCopyChip,
  SetupHint,
  SetupLayout,
  SetupMockRows,
  SetupMockTerminal,
  SetupPreview,
  SetupPrompts,
  SetupSteps,
} from './SetupSteps'

const steps = [
  {
    id: 'connect',
    title: 'Connect Example in Claude',
    body: <p>Open Claude › Customize › Connectors and click Connect next to Example.</p>,
    actions: <Button>Open Claude connectors</Button>,
    extra: (
      <p>
        Don&apos;t see it? Copy the connector URL{' '}
        <SetupCopyChip label="connector URL" mono value="https://example.com/api/mcp/http" />
      </p>
    ),
  },
  {
    id: 'sign-in',
    title: 'Sign in, then choose Always allow',
    body: <p>Use your usual account and click Allow.</p>,
  },
  {
    id: 'check',
    title: 'Ask your first question',
    body: (
      <>
        <p>In a new chat with Example turned on, ask:</p>
        <SetupCopyChip label="the question" value="Using Example, what can you see for me?" />
        <SetupHint>If Example answers with the data you can reach, you&apos;re set.</SetupHint>
      </>
    ),
  },
]

const meta = {
  title: 'Patterns/SetupSteps',
  component: SetupSteps,
  args: { steps, label: 'Set up Example in Claude' },
} satisfies Meta<typeof SetupSteps>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithProgress: Story = {
  args: { steps: steps.map((step, index) => ({ ...step, status: index === 0 ? 'done' : 'todo' })) },
}

export const Card: Story = {
  render: () => (
    <SetupCard>
      <p>Anything that belongs on a setup surface.</p>
    </SetupCard>
  ),
}

export const WithAside: Story = {
  render: () => (
    <SetupLayout
      main={<SetupSteps steps={steps} label="Set up Example in Claude" />}
      aside={
        <>
          <SetupPreview
            title="What you'll see"
            frame="Claude · Customize › Connectors"
            caption="Click Connect next to Example."
          >
            <SetupMockRows
              action="Connect"
              rows={[
                { id: 'drive', icon: <PlugIcon size={14} />, label: 'Drive', status: 'Connected' },
                {
                  id: 'example',
                  icon: <PlugIcon size={14} />,
                  label: 'Example',
                  status: 'Custom',
                  highlight: true,
                },
              ]}
            />
          </SetupPreview>
          <SetupPreview title="What you'll see" frame="Claude Code">
            <SetupMockTerminal
              lines={[
                { text: '/mcp', tone: 'prompt' },
                { text: 'example · needs authentication', tone: 'warn' },
                { text: 'Authenticate', tone: 'action' },
              ]}
            />
          </SetupPreview>
          <SetupPrompts
            title="Then try asking"
            prompts={['What can you see for me?', 'Summarise the latest documents shared with me']}
          />
        </>
      }
      below={<p>Having trouble? Prefer the browser?</p>}
    />
  ),
}
