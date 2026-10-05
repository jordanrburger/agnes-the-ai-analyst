import { Badge, Button, Command, Popover } from '@keboola/design'
import { Plus, X } from '@keboola/design/icons'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { T } from '../artifacts-preview/styles'
import type { TagCount } from './Places'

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
  const shown = matchTags(tags, query)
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
          <Command.Input
            aria-label="Find or create a tag"
            placeholder="Find or create a tag"
            autoFocus
            value={query}
            onValueChange={setQuery}
          />
          <Command.List>
            {!canCreate && shown.length === 0 && (
              <p className="tw:px-3 tw:py-2 tw:text-sm" style={{ color: T.textMuted, margin: 0 }}>
                {typed ? 'Tags are at most 40 characters.' : 'No tags yet. Type to create one.'}
              </p>
            )}
            {canCreate && (
              <Command.Item
                value={`${CREATE_PREFIX}${typed}`}
                icon={<Plus aria-hidden size={14} />}
                onSelect={() => pick(typed, true)}
              >
                Create tag “{typed}”
              </Command.Item>
            )}
            {shown.map((tag) => {
              const on = selected.includes(tag)
              return (
                <Command.Item
                  key={tag}
                  value={tag}
                  variant="checkbox"
                  checked={on}
                  onSelect={() => pick(tag, !on)}
                  actions={
                    counts.get(tag) ? (
                      <span
                        className="tw:text-xs tw:tabular-nums"
                        title={`On ${counts.get(tag)} of your artifacts`}
                        style={{ color: T.textMuted }}
                      >
                        {counts.get(tag)}
                      </span>
                    ) : undefined
                  }
                >
                  {tag}
                </Command.Item>
              )
            })}
          </Command.List>
        </Command>
      </Popover.Content>
    </Popover>
  )
}

export function TagsField({
  value,
  tagCounts,
  onChange,
}: {
  value: readonly string[]
  tagCounts: readonly TagCount[]
  onChange: (change: { add: string[]; remove: string[] }) => Promise<unknown>
}) {
  const [current, setCurrent] = useState<string[]>([...value])
  const key = value.join('\u0000')
  useEffect(() => {
    setCurrent(key ? key.split('\u0000') : [])
  }, [key])
  const toggle = (tag: string, on: boolean) => {
    if (on === current.includes(tag)) return
    const next = on ? [...current, tag] : current.filter((t) => t !== tag)
    setCurrent(next)
    onChange(on ? { add: [tag], remove: [] } : { add: [], remove: [tag] }).catch(() =>
      setCurrent([...value]),
    )
  }
  return (
    <ul
      aria-label="Your tags"
      className="tw:flex tw:flex-wrap tw:items-center tw:gap-1.5"
      style={{ margin: 0, padding: 0, listStyle: 'none' }}
    >
      {current.map((tag) => (
        <li key={tag}>
          <Badge
            variant="pill"
            color="gray-inverse"
            suffixVariant="inline"
            suffix={
              <Badge.Button aria-label={`Remove tag ${tag}`} onClick={() => toggle(tag, false)}>
                <X aria-hidden size={12} />
              </Badge.Button>
            }
          >
            {tag}
          </Badge>
        </li>
      ))}
      <li>
        <TagPicker
          tagCounts={tagCounts}
          selected={current}
          onToggle={toggle}
          trigger={
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-label="Edit tags"
              data-tags-trigger
            >
              <Plus aria-hidden size={14} />
              {current.length === 0 ? 'Add tag' : null}
            </Button>
          }
        />
      </li>
    </ul>
  )
}
