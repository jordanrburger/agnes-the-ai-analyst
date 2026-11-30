import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { KindTile } from './KindTile'
import { ExpandableImage } from './ExpandableImage'

function picture(width: number, height: number) {
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">` +
    `<rect width="100%" height="100%" fill="#eaf1fa" stroke="#c83232" stroke-width="8"/>` +
    `<line x1="0" y1="0" x2="${width}" y2="${height}" stroke="#2878c8" stroke-width="4"/>` +
    `<line x1="0" y1="${height}" x2="${width}" y2="0" stroke="#2878c8" stroke-width="4"/>` +
    `</svg>`
  return 'data:image/svg+xml,' + encodeURIComponent(svg)
}

const meta = {
  title: 'Patterns/ExpandableImage',
  component: ExpandableImage,
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 360 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof ExpandableImage>

export default meta
type Story = StoryObj<typeof meta>

export const WideScreenshot: Story = {
  args: {
    src: picture(1600, 400),
    alt: 'wide.png',
    style: { maxWidth: '100%', maxHeight: '18rem' },
  },
}

export const TallScreenshot: Story = {
  args: {
    src: picture(400, 1600),
    alt: 'tall.png',
    style: { maxWidth: '100%', maxHeight: '18rem' },
  },
}

export const LazyWithDimensions: Story = {
  args: {
    src: picture(1600, 900),
    alt: 'Dashboard overview',
    width: 1600,
    height: 900,
    loading: 'lazy',
    style: { maxWidth: '100%', height: 'auto' },
  },
}

export const SmallerThanTheScreen: Story = {
  args: { src: picture(120, 80), alt: 'small.png' },
}

export const FallsBackWhenItCannotLoad: Story = {
  args: { src: 'data:image/png;base64,broken', alt: 'missing.png', width: 40, height: 40 },
  render: function Render(args) {
    const [broken, setBroken] = useState(false)
    return broken ? (
      <KindTile kind="doc" size={40} />
    ) : (
      <ExpandableImage {...args} onError={() => setBroken(true)} />
    )
  },
}

export const ThumbnailOpensTheOriginal: Story = {
  args: {
    src: picture(80, 45),
    fullSrc: picture(1600, 900),
    alt: 'Screenshot',
    width: 40,
    height: 40,
    style: { objectFit: 'cover' },
  },
}
