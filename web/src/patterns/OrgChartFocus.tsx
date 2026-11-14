import type { ReactNode } from 'react'
import { GroupHeading } from './GroupHeading'
import { ListRow } from './ListRow'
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
}

export interface OrgChartFocusGroup {
  id: string
  label: string
  cards: readonly OrgChartFocusCard[]
  footer?: ReactNode
  empty?: string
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
            <ul className="org-focus__grid">
              {group.cards.map((card) => (
                <li key={card.id} data-accent={card.accent || undefined}>
                  <FocusRow card={card} />
                </li>
              ))}
            </ul>
          ) : (
            group.empty && <p className="org-focus__empty">{group.empty}</p>
          )}
          {group.footer}
        </section>
      ))}
    </div>
  )
}
