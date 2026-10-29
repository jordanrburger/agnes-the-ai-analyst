import { Checkbox, Tooltip, TooltipProvider } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { GroupToggle } from './groupToggle'
import type { RowSelection } from './IndexBody'
import { ListRow } from './ListRow'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import './ConversationList.css'

export interface ConversationGroup<T> {
  key: string
  label?: string
  rows: T[]
}

export interface ConversationRowContent {
  title: string
  href: string
  avatar: ReactNode
  preview?: ReactNode
  time?: ReactNode
  flags?: ReactNode
}

export interface ConversationListProps<T> {
  label: string
  groups: ConversationGroup<T>[]
  rowKey: (row: T) => string
  content: (row: T, group: ConversationGroup<T>) => ConversationRowContent
  selection?: RowSelection<T>
  menu?: (row: T) => OverflowMenuItem[]
  menuLabel?: (row: T) => string
}

export function ConversationFlag({ icon, label }: { icon: ReactNode; label: string }) {
  return (
    <Tooltip tooltip={label} triggerAsChild>
      <span className="conv-flag" role="img" aria-label={label}>
        {icon}
      </span>
    </Tooltip>
  )
}

function Group<T>({
  group,
  rowKey,
  content,
  selection,
  menu,
  menuLabel,
}: Omit<ConversationListProps<T>, 'label' | 'groups'> & { group: ConversationGroup<T> }) {
  const [open, setOpen] = useState(true)
  const toggle = (key: string) => {
    if (!selection) return
    const next = new Set(selection.selected)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    selection.onChange(next)
  }
  return (
    <section
      className={
        open ? 'conv-list__group fbar-cardsec' : 'conv-list__group fbar-cardsec is-collapsed'
      }
      aria-label={group.label}
    >
      {group.label && (
        <div className="fbar-cardsec__head">
          <GroupToggle
            label={group.label}
            count={group.rows.length}
            open={open}
            onToggle={() => setOpen((was) => !was)}
          />
        </div>
      )}
      {open && (
        <ul className="conv-list__rows">
          {group.rows.map((row) => {
            const key = rowKey(row)
            const shown = content(row, group)
            const selectable = selection ? (selection.selectable?.(row) ?? true) : false
            const checked = selection?.selected.has(key) ?? false
            const items = menu?.(row) ?? []
            return (
              <li
                key={key}
                className="conv-row"
                data-selectable={selectable || undefined}
                data-checked={checked || undefined}
              >
                {selectable && selection && (
                  <span className="conv-row__select">
                    <Checkbox
                      checked={checked}
                      aria-label={selection.label(row)}
                      onCheckedChange={() => toggle(key)}
                    />
                  </span>
                )}
                <ListRow
                  size="large"
                  href={shown.href}
                  mark={<span className="conv-row__avatar">{shown.avatar}</span>}
                  title={shown.title}
                  sub={shown.preview}
                  clamp={1}
                  meta={shown.time}
                  trailing={
                    shown.flags ? <span className="conv-row__flags">{shown.flags}</span> : null
                  }
                  action={
                    menu ? (
                      <span className="conv-row__menu" data-empty={items.length === 0 || undefined}>
                        {items.length > 0 && (
                          <OverflowMenu
                            variant="invisible"
                            label={menuLabel?.(row) ?? 'Actions'}
                            items={items}
                          />
                        )}
                      </span>
                    ) : undefined
                  }
                />
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

export function ConversationList<T>({ label, groups, ...rest }: ConversationListProps<T>) {
  const { selection, rowKey } = rest
  const selecting =
    selection !== undefined &&
    groups.some((group) => group.rows.some((row) => selection.selected.has(rowKey(row))))
  return (
    <TooltipProvider>
      <div
        className="conv-list"
        role="region"
        aria-label={label}
        data-selecting={selecting || undefined}
      >
        {groups.map((group) => (
          <Group key={group.key} group={group} {...rest} />
        ))}
      </div>
    </TooltipProvider>
  )
}
