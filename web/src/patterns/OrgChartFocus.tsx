import type { ReactNode } from 'react'
import { GroupHeading } from './GroupHeading'
import { ListRow } from './ListRow'
import { LongList } from './LongList'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'
import { StateView } from './StateView'
import { OrgChartMark } from './orgChartMark'
import './OrgChart.css'

export interface OrgChartFocusCard {
  id: string
  title: ReactNode
  href: string
  subtitle?: string
  note?: string
  noteTone?: 'warning' | 'danger'
  avatar?: ReactNode
  photoUrl?: string
  tooltip?: string
  accent?: boolean
  searchText?: string[]
}

export interface OrgChartFocusGroup {
  id: string
  label: string
  cards: readonly OrgChartFocusCard[]
  footer?: ReactNode
  empty?: string
  filterable?: boolean
  noun?: { one: string; other: string }
  nothingFound?: string
}

export interface OrgChartFocusProps {
  label: string
  aboveLabel: string
  above: readonly OrgChartFocusCard[]
  focus?: OrgChartFocusCard
  focusAction?: ReactNode
  note?: ReactNode
  groups: readonly OrgChartFocusGroup[]
}

function FocusRow({ card, here }: { card: OrgChartFocusCard; here?: boolean }) {
  return (
    <ListRow
      card
      size="large"
      clamp={2}
      href={card.href}
      mark={<OrgChartMark avatar={card.avatar} photoUrl={card.photoUrl} />}
      title={card.title}
      sub={card.subtitle}
      note={card.note}
      noteTone={card.noteTone}
      tooltip={card.tooltip}
      selected={here}
    />
  )
}

const CARD_NOUN = { one: 'person', other: 'people' }

function GroupCards({ group }: { group: OrgChartFocusGroup }) {
  const grid = (cards: readonly OrgChartFocusCard[]) => (
    <ul className="org-focus__grid">
      {cards.map((card) => (
        <li key={card.id} data-accent={card.accent || undefined}>
          <FocusRow card={card} />
        </li>
      ))}
    </ul>
  )
  if (group.filterable === false || group.cards.length <= QUICK_FILTER_THRESHOLD)
    return grid(group.cards)
  return (
    <LongList
      rows={[...group.cards]}
      noun={group.noun ?? CARD_NOUN}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(card, term) =>
        matchesAllTerms(
          card.searchText ?? [
            typeof card.title === 'string' ? card.title : '',
            card.subtitle ?? '',
          ],
          term,
        )
      }
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView
            state="nothing_found"
            message={group.nothingFound ?? 'Nobody here matches your search.'}
          />
        ) : (
          grid(visible)
        )
      }
    </LongList>
  )
}

export function OrgChartFocus({
  label,
  aboveLabel,
  above,
  focus,
  focusAction,
  note,
  groups,
}: OrgChartFocusProps) {
  return (
    <div className="org-focus" role="group" aria-label={label}>
      {above.length > 0 && (
        <nav aria-label={aboveLabel}>
          <ol className="org-focus__above">
            {above.map((card) => (
              <li key={card.id} data-accent={card.accent || undefined}>
                <FocusRow card={card} />
              </li>
            ))}
          </ol>
        </nav>
      )}
      {focus && (
        <div className="org-focus__here" data-accent={focus.accent || undefined}>
          <FocusRow card={focus} here />
          {focusAction}
        </div>
      )}
      {note}
      {groups.map((group) => (
        <section key={group.id} className="org-focus__group" aria-labelledby={`focus-${group.id}`}>
          <GroupHeading
            id={`focus-${group.id}`}
            level="h3"
            label={group.label}
            count={group.cards.length}
          />
          {group.cards.length > 0 ? (
            <GroupCards group={group} />
          ) : (
            group.empty && <p className="org-focus__empty">{group.empty}</p>
          )}
          {group.footer}
        </section>
      ))}
    </div>
  )
}
