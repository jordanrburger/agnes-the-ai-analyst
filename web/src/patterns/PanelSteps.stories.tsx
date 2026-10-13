import { Label, TextInput } from '@keboola/design'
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
              <>
                <Label htmlFor="story-email">Email</Label>
                <TextInput id="story-email" value={email} onValueChange={setEmail} />
              </>
            ),
            validate: () => (email.trim() ? null : 'An email is required.'),
          },
          {
            label: 'Team',
            body: (
              <>
                <Label htmlFor="story-team">Team</Label>
                <TextInput id="story-team" value={team} onValueChange={setTeam} />
              </>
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

export const IndicatorInProgress: Story = {}

export const IndicatorSkippedStep: Story = {
  args: { current: 3, skipped: [2] },
}

export const IndicatorFinished: Story = {
  args: { current: 4 },
}
