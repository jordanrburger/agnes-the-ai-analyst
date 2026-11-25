import { BookText, Palette, Trash2 } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ViewTabs, type ViewPlace, type ViewTab, type ViewTabsProps } from './ViewTabs'

const VIEWS: ViewTab[] = [
  { id: 'all', label: 'All', count: 48, href: '#all' },
  { id: 'mine', label: 'Mine', count: 12, href: '#mine' },
  { id: 'shared', label: 'Shared with me', count: 9, href: '#shared' },
]

const SAVED: ViewTab[] = [
  { id: 'v1', label: 'Pricing drafts', href: '#v1', saved: true },
  { id: 'v2', label: 'Quarterly review', href: '#v2', saved: true, changed: true },
]

const PLACES: ViewPlace[] = [
  {
    id: 'design-systems',
    label: 'Design systems',
    icon: <Palette aria-hidden size={14} />,
    href: '#ds',
  },
  {
    id: 'content-systems',
    label: 'Content systems',
    icon: <BookText aria-hidden size={14} />,
    href: '#cs',
  },
  { id: 'trash', label: 'Trash', icon: <Trash2 aria-hidden size={14} />, href: '#trash' },
]

function Interactive(props: ViewTabsProps) {
  const [activeId, setActiveId] = useState<string | null>(props.activeId)
  const [placeId, setPlaceId] = useState<string | null>(props.activePlaceId ?? null)
  return (
    <div style={{ maxWidth: props.compact ? 520 : 960 }}>
      <ViewTabs
        {...props}
        activeId={activeId}
        activePlaceId={placeId}
        onSelect={(id, kind) => {
          if (kind === 'view') {
            setActiveId(id)
            setPlaceId(null)
          } else {
            setActiveId(null)
            setPlaceId(id)
          }
        }}
      />
    </div>
  )
}

const meta = {
  title: 'Patterns/ViewTabs',
  component: ViewTabs,
  parameters: { chrome: 'admin' },
  args: { views: VIEWS, activeId: 'all' },
  render: (args) => <Interactive {...args} />,
} satisfies Meta<typeof ViewTabs>

export default meta
type Story = StoryObj<typeof meta>

export const BuiltInViewsOnly: Story = {}

export const WithHintsAndDescription: Story = {
  args: {
    views: [
      { id: 'all', label: 'All', href: '#all', hint: 'Every artifact you can open' },
      { id: 'mine', label: 'Mine', href: '#mine', hint: 'Artifacts you made' },
      {
        id: 'shared',
        label: 'Shared with me',
        href: '#shared',
        hint: 'Artifacts others shared with you',
      },
    ],
    activeId: 'mine',
    description:
      'Artifacts you made, newest first. Hover a view to see what it holds before you pick it.',
  },
}

export const WithPlaces: Story = {
  args: { places: PLACES },
}

export const SavedViewsAndChangedDot: Story = {
  args: {
    views: [...VIEWS, ...SAVED],
    activeId: 'v2',
    places: PLACES,
    onNew: () => undefined,
    onEdit: () => undefined,
  },
}

export const PlaceOpen: Story = {
  args: { places: PLACES, activeId: null, activePlaceId: 'trash' },
}

export const IconOnlyPlaces: Story = {
  args: { views: [...VIEWS, ...SAVED], places: PLACES, compact: true },
}

export const IconOnlyPlacesWithOneOpen: Story = {
  args: {
    views: [...VIEWS, ...SAVED],
    places: PLACES,
    compact: true,
    activeId: null,
    activePlaceId: 'trash',
  },
}

export const ManyViewsOverflow: Story = {
  args: {
    views: [
      ...VIEWS,
      ...Array.from({ length: 8 }, (_, i) => ({
        id: `s${i}`,
        label: `Saved view number ${i + 1}`,
        href: `#s${i}`,
        saved: true,
      })),
    ],
    places: PLACES,
    onNew: () => undefined,
    onEdit: () => undefined,
  },
}

export const Phone: Story = {
  args: {
    views: [...VIEWS, ...SAVED],
    activeId: 'v2',
    places: PLACES,
    narrow: true,
    onNew: () => undefined,
    onEdit: () => undefined,
  },
}
