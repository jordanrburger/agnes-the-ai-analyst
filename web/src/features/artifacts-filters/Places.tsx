import { SectionNav, type SectionNavGroup } from '@keboola/design'
import {
  Building2,
  Eye,
  LayoutGrid,
  Palette,
  Tag,
  Trash2,
  User,
  Users,
} from '@keboola/design/icons'
import { useState, type MouseEvent } from 'react'
import { T } from '../artifacts-preview/styles'
import { DESIGN_SYSTEMS_PATH } from './api'
import { PLACE_TITLES, type Place } from './state'

export type PlaceCounts = Partial<Record<Place, number | string>>

export interface TagCount {
  tag: string
  count: number
}

const TAG_PREFIX = 'tag:'
const TAGS_GROUP = 'tags'
const DESIGN_SYSTEMS = 'design-systems'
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

export function placeGroups(
  isAdmin: boolean,
  tags: readonly TagCount[],
  hidden = 0,
): SectionNavGroup[] {
  const groups = [
    item('all', LayoutGrid),
    item('mine', User),
    item('shared', Users),
    item('watching', Eye),
  ]
  if (isAdmin) groups.push(item('instance', Building2))
  groups.push(item('trash', Trash2))
  if (tags.length > 0)
    groups.push({
      id: TAGS_GROUP,
      title: 'My tags',
      icon: Tag,
      children: [
        ...tags.map((t) => ({ id: `${TAG_PREFIX}${t.tag}`, title: t.tag })),
        ...(hidden > 0 ? [{ id: MORE_TAGS, title: `Show ${hidden} more` }] : []),
        ...(hidden < 0 ? [{ id: MORE_TAGS, title: 'Show fewer' }] : []),
      ],
    })
  groups.push({ id: DESIGN_SYSTEMS, title: 'Design systems', icon: Palette, children: [] })
  return groups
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
  hrefFor,
  tagHref,
  onPlace,
  onTag,
}: {
  active: Place
  activeTag?: string
  isAdmin: boolean
  counts: PlaceCounts
  tags: readonly TagCount[]
  hrefFor: (place: Place) => string
  tagHref: (tag: string) => string
  onPlace: (place: Place) => void
  onTag: (tag: string) => void
}) {
  const [showAll, setShowAll] = useState(false)
  const shown = visibleTags(tags, activeTag, showAll)
  return (
    <SectionNav
      label="Artifacts"
      groups={placeGroups(
        isAdmin,
        shown,
        showAll && tags.length > TAGS_SHOWN ? -1 : tags.length - shown.length,
      )}
      activeId={active === 'tag' && activeTag ? `${TAG_PREFIX}${activeTag}` : active}
      renderItem={({ targetId, children, itemProps }) => {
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
              {children}
            </a>
          )
        if (targetId === DESIGN_SYSTEMS)
          return (
            <a href={DESIGN_SYSTEMS_PATH} {...itemProps}>
              {children}
            </a>
          )
        const tag = targetId.startsWith(TAG_PREFIX) ? targetId.slice(TAG_PREFIX.length) : null
        const place = targetId as Place
        const count = tag !== null ? undefined : counts[place]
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
      }}
    />
  )
}
