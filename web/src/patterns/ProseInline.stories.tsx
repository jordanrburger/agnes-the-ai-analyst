import type { Meta, StoryObj } from '@storybook/react-vite'
import { ReadMore } from './ReadMore'
import { ProseInline } from './ProseInline'

const meta = {
  title: 'Patterns/ProseInline',
  component: ProseInline,
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 520 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof ProseInline>

export default meta
type Story = StoryObj<typeof meta>

export const Formatted: Story = {
  args: {
    source:
      'There is **no expense ledger at all**, so use `is_bench` instead.\n\n- first point\n- second point',
  },
}

export const UntrustedQuote: Story = {
  args: {
    source:
      '# Heading\n\n![tracker](https://example.invalid/pixel.png) [docs](https://example.com) [bad](javascript:alert(1)) <b onclick="x()">raw</b>',
  },
}

export const SameOriginImages: Story = {
  args: {
    sameOriginImages: true,
    source:
      '# Heading\n\nA same-origin image is drawn:\n\n![orb](/static/img/agnes-orb.png)\n\nAn off-origin image becomes a link:\n\n![tracker](https://example.invalid/pixel.png)',
  },
}

export const FillsItsContainer: Story = {
  args: {
    fill: true,
    source:
      'Without `fill` the text and its tables stop at the reading measure.\n\n| Product | Current list | Proposed list | Change % | Expected margin | Reason |\n|---|---|---|---|---|---|\n| AX-LT-30000 | 40.06 | 43.67 | +9.0% | 24.24% | Aug-2026 +9% cost increase |',
  },
  decorators: [
    (Story) => (
      <div style={{ width: 1000 }}>
        <Story />
      </div>
    ),
  ],
}

export const ClampedInReadMore: Story = {
  args: {
    source: Array.from(
      { length: 8 },
      (_, n) => `Paragraph ${n + 1} of a long quoted message.`,
    ).join('\n\n'),
  },
  render: (args) => (
    <ReadMore lines={4}>
      <ProseInline {...args} />
    </ReadMore>
  ),
}
