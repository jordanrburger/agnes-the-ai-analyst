import type { Meta, StoryObj } from '@storybook/react-vite'
import { STEP_KIND_LABEL, STEP_KINDS, StepKindIcon } from './stepKind'

const meta = {
  title: 'Patterns/StepKindIcon',
  component: StepKindIcon,
} satisfies Meta<typeof StepKindIcon>

export default meta
type Story = StoryObj<typeof meta>

export const Kinds: Story = {
  args: { kind: 'data' },
  render: () => (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
      {STEP_KINDS.map((kind) => (
        <li key={kind} className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
          <StepKindIcon kind={kind} />
          {STEP_KIND_LABEL[kind]}
        </li>
      ))}
    </ul>
  ),
}

export const Problem: Story = {
  args: { kind: 'data', problem: true },
}
