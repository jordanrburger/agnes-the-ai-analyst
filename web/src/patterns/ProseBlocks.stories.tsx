import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { useState } from 'react'
import {
  CapabilityChip,
  CapabilityGrid,
  DiagramFigure,
  DiagramViewer,
  DividerBand,
  ScreenshotFigure,
} from './ProseBlocks'

const meta = {
  title: 'Patterns/ProseBlocks',
  component: CapabilityGrid,
  args: {
    items: [
      {
        title: 'Ask questions',
        text: 'Query governed data in plain language.',
        requires: 'Requires a connected data source',
        status: { label: 'Available', tone: 'ready' },
      },
      {
        title: 'Payments',
        text: 'Let agents pay for tools.',
        status: { label: 'Needs setup', tone: 'needs-you' },
      },
    ],
  },
} satisfies Meta<typeof CapabilityGrid>

export default meta
type Story = StoryObj<typeof meta>

export const Capabilities: Story = {}

export const Chips: Story = {
  render: () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <CapabilityChip chip={{ tone: 'ready', label: 'On here' }} />
      <CapabilityChip chip={{ tone: 'paused', label: 'Off — your admin can turn it on' }} />
      <CapabilityChip chip={{ tone: 'unavailable', label: 'Not available here' }} />
      <CapabilityChip
        chip={{
          tone: 'ready',
          label: 'On here',
          kind: { label: 'Experimental', color: 'amber-inverse' },
        }}
      />
      <CapabilityChip chip={{ kind: { label: 'Admin turns on', color: 'gray-inverse' } }} />
    </div>
  ),
}

export const Screenshot: Story = {
  render: () => (
    <ScreenshotFigure
      src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='640' height='360'%3E%3Crect width='100%25' height='100%25' fill='%23eaf1fa'/%3E%3C/svg%3E"
      alt="Dashboard overview"
      width={640}
      height={360}
      caption="The dashboard after the first sync."
    />
  ),
}

export const Diagram: Story = {
  render: () => (
    <DiagramFigure
      caption="How a request flows."
      source={'flowchart LR\n  A[Client] --> B[API] --> C[Worker]'}
    />
  ),
}

const WIDE_FLOW =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 220">' +
  Array.from(
    { length: 8 },
    (_, step) =>
      `<rect x="${step * 200 + 10}" y="80" width="160" height="60" rx="8" fill="none" stroke="currentColor"/><text x="${step * 200 + 90}" y="115" text-anchor="middle" fill="currentColor" font-size="14">Step ${step + 1}</text>`,
  ).join('') +
  '</svg>'

function ViewerStory() {
  const [open, setOpen] = useState(true)
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        Open the diagram
      </Button>
      <DiagramViewer open={open} name="Order flow" svg={WIDE_FLOW} onClose={() => setOpen(false)} />
    </>
  )
}

export const Viewer: Story = {
  render: () => <ViewerStory />,
}

export const Divider: Story = {
  render: () => <DividerBand label="Below: for builders" />,
}
