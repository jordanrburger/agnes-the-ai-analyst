import { Layers, Brain } from '@keboola/design/icons'
import { FactList, StatusMark, type DetailSection } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { MemoryItemCard } from './MemoryItemCard'
import type { MemoryDomain } from './types'
import { availability } from './words'

const ICON = 16

export const mainSections = (domain: MemoryDomain): DetailSection[] => [
  {
    id: 'items',
    title: 'Items in this domain',
    icon: <Brain aria-hidden size={ICON} />,
    body:
      domain.items.length > 0 ? (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {domain.items.map((item) => (
            <MemoryItemCard key={item.id} item={item} />
          ))}
        </div>
      ) : (
        <StateView
          state="empty"
          message="No items in this domain yet. Items show up here once a reviewed proposal adds one to this domain."
        />
      ),
  },
]

export const asideSections = (domain: MemoryDomain): DetailSection[] => {
  const state = availability(domain)
  return [
    {
      id: 'facts',
      title: '',
      body: (
        <FactList
          facts={[
            {
              label: 'Items',
              value: domain.items.length ? String(domain.items.length) : 'None yet',
            },
          ]}
        />
      ),
    },
    {
      id: 'availability',
      title: 'Availability',
      icon: <Layers aria-hidden size={ICON} />,
      body: (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <StatusMark tone={state.tone} label={state.label} />
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{state.note}</p>
        </div>
      ),
    },
  ]
}
