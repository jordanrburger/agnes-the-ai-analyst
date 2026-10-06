import {
  Collapsible,
  SectionNav,
  type SectionNavGroup,
  type SectionNavItemRenderProps,
} from '@keboola/design'
import {
  Building2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Eye,
  Hash,
  LayoutGrid,
  Palette,
  Tag,
  Trash2,
  User,
  Users,
} from '@keboola/design/icons'
import { useState, type MouseEvent } from 'react'
import { T } from '../artifacts-preview/styles'
import { PLACE_TITLES, type Place } from './state'

export type PlaceCounts = Partial<Record<Place, number | string>>

export interface TagCount {
  tag: string
  count: number
}

const TAGS_OPEN_KEY = 'artifacts-filters:tags-open'

function readTagsOpen(): boolean {
  try {
    return window.localStorage.getItem(TAGS_OPEN_KEY) !== 'false'
  } catch {
    return true
  }
}

function writeTagsOpen(open: boolean) {
  try {
    window.localStorage.setItem(TAGS_OPEN_KEY, String(open))
  } catch {
    return
  }
}

const TAG_PREFIX = 'tag:'
const TAGS_GROUP = 'tags'
const MORE_TAGS = 'tags-more'
export const TAGS_SHOWN = 8

export function visibleTags(
  tags: readonly TagCount[],
  activeTag: string | undefined,
  showAll: boolean,
): TagCount[] {
  if (showAll || tags.length <= TAGS_SHOWN) return [...tags]
  const top = tags.slice(0, TAGS_SHOWN)
  const active = tags.find((t) => t.tag === activeTag)
  return active && !top.includes(active) ? [...top, active] : top
}

function item(place: Place, icon: SectionNavGroup['icon']): SectionNavGroup {
  return { id: place, title: PLACE_TITLES[place], icon, children: [] }
}

export function placeItems(isAdmin: boolean): SectionNavGroup[] {
  const items = [
    item('all', LayoutGrid),
    item('mine', User),
    item('shared', Users),
    item('watching', Eye),
  ]
  if (isAdmin) items.push(item('instance', Building2))
  return items
}

export function utilityItems(): SectionNavGroup[] {
  return [item('design-systems', Palette), item('trash', Trash2)]
}

function tagItems(shown: readonly TagCount[], moreLabel: string | null): SectionNavGroup[] {
  return [
    ...shown.map((t) => ({ id: `${TAG_PREFIX}${t.tag}`, title: t.tag, icon: Hash, children: [] })),
    ...(moreLabel
      ? [
          {
            id: MORE_TAGS,
            title: moreLabel,
            icon: moreLabel === 'Show fewer' ? ChevronUp : ChevronDown,
            children: [],
          },
        ]
      : []),
  ]
}

export interface PlacesNavProps {
  active: Place
  activeTag?: string
  isAdmin: boolean
  counts: PlaceCounts
  tags: readonly TagCount[]
  compact: boolean
  hrefFor: (place: Place) => string
  tagHref: (tag: string) => string
  onPlace: (place: Place) => void
  onTag: (tag: string) => void
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return !(event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey)
}

export function PlacesNav({
  active,
  activeTag,
  isAdmin,
  counts,
  tags,
  compact,
  hrefFor,
  tagHref,
  onPlace,
  onTag,
}: PlacesNavProps) {
  const [showAll, setShowAll] = useState(false)
  const [tagsOpen, setTagsOpen] = useState(readTagsOpen)
  const shown = visibleTags(tags, activeTag, showAll)
  const hidden = tags.length - shown.length
  const moreLabel =
    hidden > 0 ? `Show ${hidden} more` : showAll && tags.length > TAGS_SHOWN ? 'Show fewer' : null
  const activeId = activeTag ? `${TAG_PREFIX}${activeTag}` : active

  const renderItem = ({ targetId, children, itemProps }: SectionNavItemRenderProps) => {
    if (targetId === MORE_TAGS)
      return (
        <a
          href="#all-tags"
          {...itemProps}
          role="button"
          onClick={(event: MouseEvent<HTMLAnchorElement>) => {
            event.preventDefault()
            setShowAll((all) => !all)
          }}
        >
          <span style={{ color: T.textMuted }}>{children}</span>
        </a>
      )
    const tag = targetId.startsWith(TAG_PREFIX) ? targetId.slice(TAG_PREFIX.length) : null
    const place = targetId as Place
    const count = tag === null ? counts[place] : undefined
    return (
      <a
        href={tag !== null ? tagHref(tag) : hrefFor(place)}
        {...itemProps}
        onClick={(event: MouseEvent<HTMLAnchorElement>) => {
          itemProps.onClick(event)
          if (itemProps['aria-expanded'] !== undefined) {
            event.preventDefault()
            return
          }
          if (!isPlainClick(event)) return
          event.preventDefault()
          if (tag !== null) onTag(tag)
          else onPlace(place)
        }}
      >
        {children}
        {itemProps['aria-expanded'] === undefined && count !== undefined && count !== 0 && (
          <span
            className="tw:ml-auto tw:pl-2 tw:text-xs tw:tabular-nums"
            style={{ color: T.textMuted }}
          >
            {count}
          </span>
        )}
      </a>
    )
  }

  if (compact) {
    const groups: SectionNavGroup[] = [...placeItems(isAdmin)]
    if (tags.length > 0)
      groups.push({
        id: TAGS_GROUP,
        title: 'Tags',
        icon: Tag,
        children: tagItems(shown, moreLabel),
      })
    groups.push(...utilityItems())
    return (
      <SectionNav label="Artifacts" groups={groups} activeId={activeId} renderItem={renderItem} />
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <SectionNav
        label="Places"
        groups={placeItems(isAdmin)}
        activeId={activeId}
        renderItem={renderItem}
      />
      {tags.length > 0 && (
        <Collapsible
          open={tagsOpen || activeTag !== undefined}
          onOpenChange={(open) => {
            if (activeTag !== undefined) return
            setTagsOpen(open)
            writeTagsOpen(open)
          }}
        >
          <Collapsible.Trigger
            className="tw:flex tw:w-full tw:items-center tw:gap-1.5 tw:px-3 tw:py-1 tw:text-xs tw:font-semibold tw:tracking-wide tw:uppercase"
            style={{ color: T.textMuted }}
          >
            {tagsOpen || activeTag !== undefined ? (
              <ChevronDown aria-hidden size={14} />
            ) : (
              <ChevronRight aria-hidden size={14} />
            )}
            Tags
            <span className="tw:ml-auto tw:font-normal tw:tabular-nums">{tags.length}</span>
          </Collapsible.Trigger>
          <Collapsible.Content>
            <SectionNav
              label="Tags"
              groups={tagItems(shown, moreLabel)}
              activeId={activeId}
              renderItem={renderItem}
            />
          </Collapsible.Content>
        </Collapsible>
      )}
      <SectionNav
        label="More"
        groups={utilityItems()}
        activeId={activeId}
        renderItem={renderItem}
      />
    </div>
  )
}
