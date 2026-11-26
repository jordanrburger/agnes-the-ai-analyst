import type { Meta, StoryObj } from '@storybook/react-vite'
import { RadioGroup } from '@keboola/design'
import { useState } from 'react'
import { ChoiceTextField, type ChoiceTextFieldProps } from './ChoiceTextField'

const meta = {
  title: 'Patterns/ChoiceTextField',
  component: ChoiceTextField,
  parameters: {
    docs: {
      description: {
        component:
          'A borderless text field that sits inside a choice row (a radio-block or boxed checkbox item) as its label, so "Something else" looks and behaves like the other options: same box, same number, same selected state. Enter confirms.',
      },
    },
  },
  args: {
    value: '',
    label: 'Something else',
    placeholder: 'Something else…',
    onChange: () => {},
  },
} satisfies Meta<typeof ChoiceTextField>

export default meta
type Story = StoryObj<typeof meta>

function ChoiceList(args: ChoiceTextFieldProps) {
  const [picked, setPicked] = useState('')
  const [text, setText] = useState('')
  return (
    <div style={{ width: 480 }}>
      <RadioGroup
        variant="radio-block"
        orientation="vertical"
        aria-label="Data mode"
        value={text.trim() ? 'own' : picked}
        onValueChange={(next) => setPicked(next === 'own' ? '' : next)}
      >
        <RadioGroup.Item
          value="viewer"
          description="Each reader sees numbers within their own access."
        >
          Viewer
        </RadioGroup.Item>
        <RadioGroup.Item value="own">
          <ChoiceTextField
            {...args}
            value={text}
            onChange={(next) => {
              setText(next)
              if (next.trim()) setPicked('')
            }}
          />
        </RadioGroup.Item>
      </RadioGroup>
    </div>
  )
}

export const InAChoiceList: Story = { render: (args) => <ChoiceList {...args} /> }
