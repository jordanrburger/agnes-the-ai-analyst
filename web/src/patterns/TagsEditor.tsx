import { Badge, Button, Command, Popover } from '@keboola/design'
import { Check, Plus, X } from '@keboola/design/icons'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

export interface TagCount {
  tag: string
  count: number
}

const MAX_TAG_LENGTH = 40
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

const PLURAL = { tag: 'tags', label: 'labels' } as const
const PLURAL_TITLE = { tag: 'Tags', label: 'Labels' } as const

export interface TagPickerProps {
  trigger: ReactNode
  tagCounts: readonly TagCount[]
  selected: readonly string[]
  closeOnPick?: boolean
  noun?: 'tag' | 'label'
  onToggle: (tag: string, on: boolean) => void
}

export function TagPicker({
  trigger,
  tagCounts,
  selected,
  closeOnPick = false,
  noun = 'tag',
  onToggle,
}: TagPickerProps) {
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
    ? `No ${PLURAL[noun]} yet. Type to create one.`
    : matches.length > 0
      ? `Every matching ${noun} is already on it.`
      : `${PLURAL_TITLE[noun]} are at most 40 characters.`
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
      <Popover.Content
        align="start"
        aria-label={PLURAL_TITLE[noun]}
        collisionPadding={16}
        className="tw:w-72 tw:p-0"
      >
        <Command loop shouldFilter={false}>
          <Command.Content>
            <Command.Input
              aria-label={`Find or create a ${noun}`}
              placeholder={`Find or create a ${noun}`}
              autoFocus
              value={query}
              onValueChange={setQuery}
            />
            <Command.List className="tw:max-h-64">
              {!canCreate && shown.length === 0 && (
                <p
                  className="tw:px-3 tw:py-2 tw:text-sm"
                  style={{ color: 'var(--ds-text-muted)', margin: 0 }}
                >
                  {emptyText}
                </p>
              )}
              {alreadyOn.length > 0 && (shown.length > 0 || canCreate) && (
                <p
                  className="tw:px-3 tw:py-1 tw:text-xs"
                  style={{ color: 'var(--ds-text-muted)', margin: 0 }}
                >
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
                      on ? (
                        <Check aria-hidden size={16} style={{ color: 'var(--ds-primary)' }} />
                      ) : (
                        <span />
                      )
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
                        style={{ color: 'var(--ds-text-muted)' }}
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
                  Create {noun} “{typed}”
                </Command.Item>
              )}
            </Command.List>
          </Command.Content>
        </Command>
      </Popover.Content>
    </Popover>
  )
}

export function TagsEditor({
  value,
  tagCounts,
  noun = 'tag',
  onChange,
}: {
  value: readonly string[]
  tagCounts: readonly TagCount[]
  noun?: 'tag' | 'label'
  onChange: (change: { add: string[]; remove: string[] }) => Promise<unknown>
}) {
  const [current, setCurrent] = useState<string[]>([...value])
  const [saving, setSaving] = useState(0)
  const listRef = useRef<HTMLUListElement | null>(null)
  const key = value.join('\u0000')
  useEffect(() => {
    if (saving === 0) setCurrent(key ? key.split('\u0000') : [])
  }, [key, saving])
  const toggle = (tag: string, on: boolean) => {
    if (on === current.includes(tag)) return
    const next = on ? [...current, tag] : current.filter((t) => t !== tag)
    setCurrent(next)
    setSaving((n) => n + 1)
    onChange(on ? { add: [tag], remove: [] } : { add: [], remove: [tag] })
      .catch(() => undefined)
      .finally(() => setSaving((n) => n - 1))
  }
  const remove = (tag: string) => {
    toggle(tag, false)
    listRef.current?.querySelector<HTMLElement>('[data-tags-trigger]')?.focus()
  }
  return (
    <ul
      ref={listRef}
      aria-label={`Your ${PLURAL[noun]}`}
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
              <Badge.Button aria-label={`Remove ${noun} ${tag}`} onClick={() => remove(tag)}>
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
          noun={noun}
          onToggle={toggle}
          trigger={
            <Button type="button" variant="invisible" size="small" data-tags-trigger>
              <Plus aria-hidden size={14} />
              Add {noun}
            </Button>
          }
        />
      </li>
    </ul>
  )
}
