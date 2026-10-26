import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { GooPill, Segmented } from './Segmented'

const meta = {
  title: 'Patterns/Segmented',
  component: Segmented,
} satisfies Meta<typeof Segmented>

export default meta
type Story = StoryObj<typeof meta>

function Tabs() {
  const [value, setValue] = useState('runs')
  return (
    <Segmented
      type="single"
      aria-label="Panel view"
      value={value}
      onValueChange={(next: string) => next && setValue(next)}
    >
      <Segmented.Item value="runs">Runs</Segmented.Item>
      <Segmented.Item value="files">Files</Segmented.Item>
      <Segmented.Item value="about">About</Segmented.Item>
    </Segmented>
  )
}

export const PanelTabs: Story = {
  args: { type: 'single' },
  render: () => <Tabs />,
}

function Links() {
  const [value, setValue] = useState('all')
  return (
    <nav aria-label="Views" className="tab-strip">
      <div className="view-slices tw:flex">
        <GooPill selector='[aria-current="page"]' attribute="aria-current" />
        {['all', 'data', 'files', 'memory'].map((id) => (
          <a
            key={id}
            href={`#${id}`}
            className={value === id ? 'tab-strip__item is-active' : 'tab-strip__item'}
            aria-current={value === id ? 'page' : undefined}
            onClick={(event) => {
              event.preventDefault()
              setValue(id)
            }}
          >
            {id.charAt(0).toUpperCase() + id.slice(1)}
          </a>
        ))}
      </div>
    </nav>
  )
}

export const ViewSlices: Story = {
  args: { type: 'single' },
  render: () => <Links />,
}
