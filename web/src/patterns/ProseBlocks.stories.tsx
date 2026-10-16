import type { Meta, StoryObj } from '@storybook/react-vite'
import { CapabilityGrid, DiagramFigure, DividerBand, ScreenshotFigure } from './ProseBlocks'

function sketch(width: number, height: number) {
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">` +
    `<rect width="100%" height="100%" fill="#eaf1fa" stroke="#2878c8" stroke-width="6"/></svg>`
  return 'data:image/svg+xml,' + encodeURIComponent(svg)
}

const meta = {
  title: 'Patterns/ProseBlocks',
  component: CapabilityGrid,
} satisfies Meta<typeof CapabilityGrid>

export default meta
type Story = StoryObj<typeof meta>

export const Capabilities: Story = {
  args: {
    items: [
      {
        title: 'Ask questions',
        text: 'Query governed data in plain language.',
        requires: 'Requires a connected data source',
        status: { label: 'Available', tone: 'success' },
      },
      {
        title: 'Publish artifacts',
        text: 'Share a page at a stable link.',
        status: { label: 'Not enabled', tone: 'neutral' },
      },
      {
        title: 'Payments',
        text: 'Let agents pay for tools.',
        requires: 'Requires admin approval',
        status: { label: 'Needs setup', tone: 'warn' },
      },
    ],
  },
}

export const Screenshot: Story = {
  args: { items: [] },
  render: () => (
    <ScreenshotFigure
      src={sketch(1280, 720)}
      alt="Dashboard overview"
      width={1280}
      height={720}
      caption="The dashboard after the first sync."
    />
  ),
}

export const Diagram: Story = {
  args: { items: [] },
  render: () => (
    <DiagramFigure
      caption="How a request flows."
      source={'flowchart LR\n  A[Client] --> B[API] --> C[Worker] --> D[(Postgres)] --> E[Report]'}
    />
  ),
}

export const Divider: Story = {
  args: { items: [] },
  render: () => <DividerBand label="Below: for builders" />,
}
