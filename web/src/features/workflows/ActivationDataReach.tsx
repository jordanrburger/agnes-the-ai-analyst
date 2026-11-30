import { ButtonInline, Checkbox, Collapsible } from '@keboola/design'
import { useId } from 'react'
import { AccessCell, ResourceChip, ResourceGroup } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { artifactAccessLabel } from '../artifact-viewer/bar'
import type { DataReach, ReachPlace, ReachSource } from './activationSummary'
import type { Disclosure } from './types'

const SHORT_AUDIENCE = 40

const FALLBACK_CONFIRM = 'I understand that this data may reach these places.'

function SourceChip({ source }: { source: ReachSource }) {
  return <ResourceChip kind={source.chip} name={source.name} title={source.id} size="sm" />
}

function PlaceChip({ place }: { place: ReachPlace }) {
  return (
    <ResourceChip
      kind={place.chip}
      glyph={place.page ? 'page' : undefined}
      name={place.name}
      title={place.id}
      state={place.hidden ? 'pending' : 'ok'}
      size="sm"
    />
  )
}

function Audience({ place }: { place: ReachPlace }) {
  if (place.sharing) {
    const { level, groups, people } = place.sharing
    const named =
      level === 'groups' && groups && groups.length > 0
        ? `${groups.join(', ')}${people ? ` and ${pluralize(people, 'person', 'people')}` : ''}`
        : null
    if (named && named.length > SHORT_AUDIENCE) {
      return (
        <>
          <AccessCell level={level} label={pluralize(groups?.length ?? 0, 'group')} size="inline" />
          <span className="tw:basis-full tw:text-sm tw:text-muted-foreground">{named}</span>
        </>
      )
    }
    return (
      <AccessCell
        level={level}
        label={named ?? artifactAccessLabel(level, groups, people)}
        size="inline"
      />
    )
  }
  return place.note ? <span className="tw:text-muted-foreground">{place.note}</span> : null
}

function Reach({ reach }: { reach: DataReach }) {
  return (
    <>
      <p className="tw:m-0">
        {`${reach.sourcesLead} `}
        <strong>{reach.sourcesCount}</strong>:
      </p>
      <ResourceGroup label="What the workflow reads" bare>
        {reach.sources.map((source) => (
          <SourceChip key={source.key} source={source} />
        ))}
      </ResourceGroup>
      <p className="tw:m-0">
        {'That data may reach '}
        <strong>{reach.placesCount}</strong>:
      </p>
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
        {reach.places.map((place) => (
          <li
            key={place.key}
            className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-x-3 tw:gap-y-1"
          >
            <PlaceChip place={place} />
            <Audience place={place} />
          </li>
        ))}
      </ul>
      <p className="tw:m-0">{reach.exposure}</p>
      {reach.places.length > 1 && (
        <Collapsible>
          <Collapsible.Trigger asChild>
            <ButtonInline>{reach.foldLabel}</ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content className="tw:flex tw:flex-col tw:gap-2 tw:pt-2">
            {reach.places.map((place) => (
              <ResourceGroup key={place.key} label={place.name}>
                {place.sources.map((source) => (
                  <SourceChip key={source.key} source={source} />
                ))}
              </ResourceGroup>
            ))}
          </Collapsible.Content>
        </Collapsible>
      )}
    </>
  )
}

export function ActivationDataReach({
  reach,
  items,
  checked,
  onCheckedChange,
  carry,
}: {
  reach: DataReach | null
  items: readonly Disclosure[]
  checked: boolean
  onCheckedChange: (on: boolean) => void
  carry: string | null
}) {
  const headingId = useId()
  return (
    <section aria-labelledby={headingId} className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
      <p id={headingId} className="tw:m-0 tw:font-semibold">
        Where data goes
      </p>
      {reach ? (
        <Reach reach={reach} />
      ) : (
        <ul className="tw:m-0 tw:pl-5">
          {items.map((item) => (
            <li key={item.id}>{item.text}</li>
          ))}
        </ul>
      )}
      {carry && <p className="tw:m-0 tw:text-muted-foreground">{carry}</p>}
      <Checkbox checked={checked} onCheckedChange={(on) => onCheckedChange(on === true)}>
        {reach?.confirm ?? FALLBACK_CONFIRM}
      </Checkbox>
    </section>
  )
}
