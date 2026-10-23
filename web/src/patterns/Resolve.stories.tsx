import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { InlineAnswer, ResolveRow } from './Resolve'

const meta = {
  title: 'Patterns/Resolve',
  component: ResolveRow,
  args: { leaving: false, children: null },
} satisfies Meta<typeof ResolveRow>

export default meta
type Story = StoryObj<typeof meta>

function Row({ name }: { name: string }) {
  const [leaving, setLeaving] = useState(false)
  return (
    <ResolveRow leaving={leaving}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '10px 0' }}>
        <span style={{ flex: 1 }}>{name} wants access to “Q3 pipeline”</span>
        <Button size="small" variant="secondary" onClick={() => setLeaving(true)}>
          Approve
        </Button>
        <Button size="small" variant="invisible" onClick={() => setLeaving(true)}>
          Decline
        </Button>
      </div>
    </ResolveRow>
  )
}

export const LeavesWhenResolved: Story = {
  render: () => (
    <div style={{ maxWidth: 560 }}>
      <Row name="Dana" />
      <Row name="Nora" />
      <Row name="Tomas" />
    </div>
  ),
}

export const AnswerInPlace: Story = {
  render: () => (
    <div style={{ maxWidth: 560 }}>
      <p style={{ margin: 0 }}>Churn digest asks: which region should the summary cover?</p>
      <InlineAnswer
        label="Answer Churn digest"
        onSend={() => undefined}
        onCancel={() => undefined}
      />
    </div>
  ),
}
