import { Command, Popover } from '@keboola/design'
import { Check, Plus } from '@keboola/design/icons'
import { useMemo, useState, type ReactNode } from 'react'
import { T } from './styles'

export interface TagCount {
  tag: string
  count: number
}

export const MAX_TAG_LENGTH = 40
const CONTROL_CHARS = /\p{Cc}/u
const CREATE_PREFIX = '\u0000create:'

export function normalizeTag(value: string): string {
  return value.replace(/\s+/g, ' ').trim().toLowerCase()
}

export function isValidTag(value: string): boolean {
  const tag = normalizeTag(value)
  return tag.length > 0 && tag.length <= MAX_TAG_LENGTH && !CONTROL_CHARS.test(tag)
}

export function pickerTags(tagCounts: readonly TagCount[], selected: readonly string[]): string[] {
  const known = tagCounts.map((t) => t.tag)
  return [...selected.filter((t) => !known.includes(t)), ...known]
}

export function matchTags(tags: readonly string[], query: string): string[] {
  const needle = normalizeTag(query)
  if (!needle) return [...tags]
  const starts = tags.filter((t) => t.startsWith(needle))
  const contains = tags.filter((t) => !t.startsWith(needle) && t.includes(needle))
  return [...starts, ...contains]
}

export function TagPicker({
  trigger,
  tagCounts,
  selected,
  closeOnPick = false,
  onToggle,
}: {
  trigger: ReactNode
  tagCounts: readonly TagCount[]
  selected: readonly string[]
  closeOnPick?: boolean
  onToggle: (tag: string, on: boolean) => void
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const counts = useMemo(() => new Map(tagCounts.map((t) => [t.tag, t.count])), [tagCounts])
  const tags = useMemo(() => pickerTags(tagCounts, selected), [tagCounts, selected])
  const typed = normalizeTag(query)
  const canCreate = isValidTag(typed) && !tags.includes(typed)
  const matches = matchTags(tags, query)
  const shown = typed ? matches.filter((t) => !selected.includes(t)) : matches
  const alreadyOn = typed ? matches.filter((t) => selected.includes(t)) : []
  const emptyText = !typed
    ? 'No labels yet. Type to create one.'
    : matches.length > 0
      ? 'Every matching label is already on it.'
      : 'Labels are at most 40 characters.'
  const pick = (tag: string, on: boolean) => {
    onToggle(tag, on)
    setQuery('')
    if (closeOnPick) setOpen(false)
  }
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (!next) setQuery('')
      }}
    >
      <Popover.Trigger asChild>{trigger}</Popover.Trigger>
      <Popover.Content align="start" collisionPadding={16} className="tw:w-72 tw:p-0">
        <Command variant="default" loop shouldFilter={false}>
          <Command.Content>
            <Command.Input
              aria-label="Find or create a label"
              placeholder="Find or create a label"
              autoFocus
              value={query}
              onValueChange={setQuery}
            />
            <Command.List className="tw:max-h-64">
              {!canCreate && shown.length === 0 && (
                <p className="tw:px-3 tw:py-2 tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
                  {emptyText}
                </p>
              )}
              {alreadyOn.length > 0 && (shown.length > 0 || canCreate) && (
                <p className="tw:px-3 tw:py-1 tw:text-xs" style={{ color: T.textMuted, margin: 0 }}>
                  Already on it: {alreadyOn.join(', ')}
                </p>
              )}
              {shown.map((tag) => {
                const on = selected.includes(tag)
                return (
                  <Command.Item
                    key={tag}
                    value={tag}
                    icon={
                      on ? <Check aria-hidden size={16} style={{ color: T.primary }} /> : <span />
                    }
                    onSelect={() => pick(tag, !on)}
                  >
                    <span className="tw:min-w-0 tw:flex-1 tw:truncate">
                      {tag}
                      {on ? <span className="tw:sr-only">, applied</span> : null}
                    </span>
                    {counts.get(tag) ? (
                      <span
                        className="tw:text-xs tw:tabular-nums"
                        title={`On ${counts.get(tag)} of your artifacts`}
                        style={{ color: T.textMuted }}
                      >
                        {counts.get(tag)}
                      </span>
                    ) : null}
                  </Command.Item>
                )
              })}
              {canCreate && (
                <Command.Item
                  value={`${CREATE_PREFIX}${typed}`}
                  icon={<Plus aria-hidden size={16} />}
                  onSelect={() => pick(typed, true)}
                >
                  Create label “{typed}”
                </Command.Item>
              )}
            </Command.List>
          </Command.Content>
        </Command>
      </Popover.Content>
    </Popover>
  )
}
