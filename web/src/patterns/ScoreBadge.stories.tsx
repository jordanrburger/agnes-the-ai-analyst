import type { Meta, StoryObj } from '@storybook/react-vite'
import { ScoreBadge, ScoreBar, ScoreRing } from './ScoreBadge'

const summary = (
  <>
    <ScoreBar label="Documentation" score={{ value: 88.6, max: 100 }} tone="ok" />
    <ScoreBar label="Data quality" score={{ value: 86.7, max: 100 }} tone="good" />
  </>
)

const meta = {
  title: 'Patterns/ScoreBadge',
  component: ScoreBadge,
  args: {
    name: 'Example Score',
    score: { value: 87.6, max: 100 },
    grade: { label: 'Good', tone: 'good' },
    summary,
    children: <p>The full report from the producer goes here.</p>,
  },
} satisfies Meta<typeof ScoreBadge>

export default meta
type Story = StoryObj<typeof meta>

export const WithReport: Story = {}

export const Provisional: Story = {
  args: { provisional: true, grade: { label: 'Fair', tone: 'warn' } },
}

export const GradeOnly: Story = {
  args: { score: null, grade: { label: 'Passed', tone: 'ok' } },
}

export const TableMark: Story = {
  args: { size: 'sm', summary: undefined, children: undefined },
}

export const Ring: Story = {
  render: () => (
    <div style={{ display: 'flex', gap: 12 }}>
      <ScoreRing score={{ value: 94, max: 100 }} tone="good" />
      <ScoreRing score={{ value: 61, max: 100 }} tone="warn" />
      <ScoreRing score={{ value: 30, max: 100 }} tone="bad" provisional />
      <ScoreRing score={{ value: 80, max: 100 }} tone="ok" size="sm" />
    </div>
  ),
}
