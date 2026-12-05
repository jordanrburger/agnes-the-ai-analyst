import { FormGroup, Label, TextInput } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { PanelSteps, PanelStepsIndicator } from './PanelSteps'

function InviteWizard() {
  const [open, setOpen] = useState(true)
  const [email, setEmail] = useState('')
  const [team, setTeam] = useState('')
  const [done, setDone] = useState<string | null>(null)
  return (
    <>
      {done && <p>Invited {done}.</p>}
      <PanelSteps
        open={open}
        onOpenChange={setOpen}
        title="Invite a person"
        subtitle="An account, and the groups that decide what reaches it."
        label="Invite steps"
        steps={[
          {
            label: 'Person',
            body: (
              <FormGroup>
                <Label htmlFor="story-email">Email</Label>
                <TextInput id="story-email" value={email} onValueChange={setEmail} />
              </FormGroup>
            ),
            validate: () => (email.trim() ? null : 'An email is required.'),
          },
          {
            label: 'Team',
            body: (
              <FormGroup>
                <Label htmlFor="story-team">Team</Label>
                <TextInput id="story-team" value={team} onValueChange={setTeam} />
              </FormGroup>
            ),
            validate: () => (team.trim() ? null : 'Pick a team.'),
          },
          {
            label: 'Review',
            body: (
              <p>
                Invite {email || 'nobody yet'} to {team || '…'}.
              </p>
            ),
          },
        ]}
        finishLabel="Invite person"
        onFinish={() => {
          setDone(email)
          setOpen(false)
        }}
      />
    </>
  )
}

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

function ConnectWizard() {
  const [open, setOpen] = useState(true)
  const [token, setToken] = useState('')
  return (
    <PanelSteps
      open={open}
      onOpenChange={setOpen}
      size="wide"
      title="Add a data source"
      label="Data source steps"
      steps={[
        {
          label: 'Connect',
          submitLabel: 'Connect & validate',
          busyLabel: 'Connecting…',
          body: (
            <FormGroup>
              <Label htmlFor="story-token">Token</Label>
              <TextInput id="story-token" value={token} onValueChange={setToken} />
            </FormGroup>
          ),
          validate: async () => {
            await wait(800)
            return token.trim() ? null : 'The token was rejected.'
          },
        },
        {
          label: 'Choose tables',
          body: <p>Pick the tables to register.</p>,
          alternative: {
            label: 'Register only & finish',
            busyLabel: 'Registering…',
            run: () => wait(600),
          },
        },
        { label: 'Share', body: <p>Pick the groups that can read the tables.</p> },
      ]}
      finishLabel="Share & finish"
      busyLabel="Sharing…"
      onFinish={() => wait(600)}
      result={{ label: 'Done', body: <p>The source is connected and its tables are syncing.</p> }}
    />
  )
}

function FinishesEarlyWizard() {
  const [open, setOpen] = useState(true)
  const [token, setToken] = useState('')
  return (
    <PanelSteps
      open={open}
      onOpenChange={setOpen}
      title="Add a data source"
      label="Data source steps"
      steps={[
        {
          label: 'Connect',
          submitLabel: token.trim() ? 'Connect' : 'Create only',
          finishes: !token.trim(),
          body: (
            <FormGroup>
              <Label htmlFor="story-early-token">Token (optional)</Label>
              <TextInput id="story-early-token" value={token} onValueChange={setToken} />
            </FormGroup>
          ),
        },
        { label: 'Share', body: <p>Pick the groups that can read the tables.</p> },
      ]}
      finishLabel="Share & finish"
      onFinish={() => wait(600)}
      result={{ label: 'Done', body: <p>Saved. Add the token later to finish connecting.</p> }}
    />
  )
}

function HoldingStep() {
  return (
    <PanelSteps
      open
      onOpenChange={() => {}}
      title="Run the inventory"
      label="Inventory steps"
      steps={[{ label: 'Inventory', body: <p>Reading 1,240 of 5,000 pages…</p>, holding: true }]}
      finishLabel="Done"
      onFinish={() => {}}
    />
  )
}

const meta = {
  title: 'Patterns/PanelSteps',
  component: PanelStepsIndicator,
  args: {
    label: 'Setup progress',
    steps: ['Connect', 'Choose tools', 'Who can use it', 'Done'],
    current: 1,
  },
} satisfies Meta<typeof PanelStepsIndicator>

export default meta
type Story = StoryObj<typeof meta>

export const Wizard: Story = {
  render: () => <InviteWizard />,
}

export const AsyncStepsWithResult: Story = {
  render: () => <ConnectWizard />,
}

export const PrimaryFinishesEarly: Story = {
  render: () => <FinishesEarlyWizard />,
}

export const HoldingWhileItRuns: Story = {
  render: () => <HoldingStep />,
}

export const IndicatorInProgress: Story = {}

export const IndicatorSkippedStep: Story = {
  args: { current: 3, skipped: [2] },
}

export const IndicatorFinished: Story = {
  args: { current: 4 },
}

export const IndicatorSixSteps: Story = {
  args: {
    label: 'Builder steps',
    steps: ['Goal', 'Sample', 'Proposal', 'Review', 'Test', 'Publish'],
    current: 3,
  },
}
