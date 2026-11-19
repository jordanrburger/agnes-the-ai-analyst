import { Badge, Button, Tooltip } from '@keboola/design'
import { BadgeCheck, Building2 } from '@keboola/design/icons'
import type { ReactNode } from 'react'
export interface TagChipProps {
  children: ReactNode
  active?: boolean
  onSelect?: () => void
  selectLabel?: string
  icon?: ReactNode
  title?: string
  pill?: boolean
}

export function TagChip({
  children,
  active = false,
  onSelect,
  selectLabel,
  icon,
  title,
  pill = false,
}: TagChipProps) {
  const fit = active ? 'tag-chip tag-chip--active' : 'tag-chip'
  const named = title ?? (typeof children === 'string' ? children : undefined)
  const badge = pill ? (
    <span
      className="tag-pill"
      data-active={active ? '' : undefined}
      title={onSelect ? undefined : named}
    >
      {icon}
      <span className="tag-pill__label">{children}</span>
    </span>
  ) : (
    <Badge.Root
      variant="tag"
      color={active ? 'blue-inverse' : 'gray-inverse'}
      title={onSelect ? undefined : named}
      className={fit}
    >
      {icon && <Badge.Addon align="inline-start">{icon}</Badge.Addon>}
      <Badge.Label>{children}</Badge.Label>
    </Badge.Root>
  )
  if (!onSelect) return badge
  return (
    <Button
      type="button"
      variant="invisible"
      size="small"
      aria-pressed={active}
      aria-label={selectLabel}
      title={selectLabel}
      onClick={(event) => {
        event.stopPropagation()
        onSelect()
      }}
      className={pill ? 'tag-pill__toggle' : `tag-chip__toggle ${fit}`}
    >
      {badge}
    </Button>
  )
}

export interface IconFlagProps {
  tooltip: string
  children: ReactNode
}

export function IconFlag({ tooltip, children }: IconFlagProps) {
  return (
    <Tooltip tooltip={tooltip} triggerAsChild>
      <span
        className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-1 tw:text-xs"
        style={{ color: 'var(--ds-text-muted)' }}
        aria-label={tooltip}
        role="img"
      >
        {children}
      </span>
    </Tooltip>
  )
}

export type TrustLevel = 'org' | 'verified' | 'community'

const TRUST = {
  org: {
    color: 'blue-inverse',
    label: 'Organization',
    title: 'Published by your organization',
  },
  verified: {
    color: 'blue-inverse',
    label: 'Verified',
    title: 'Verified: written by a user and checked by your organization',
  },
  community: {
    color: 'gray-inverse',
    label: 'Community',
    title: 'Community: written by a user, not checked by your organization',
  },
} as const

export function TrustBadge({ level }: { level: TrustLevel }) {
  const trust = TRUST[level]
  return (
    <Badge variant="tag" color={trust.color} title={trust.title}>
      {trust.label}
    </Badge>
  )
}

export function AuthorTrust({
  level,
  title,
  iconOnly = false,
}: {
  level: TrustLevel
  title?: string
  iconOnly?: boolean
}) {
  const trust = TRUST[level]
  return (
    <Tooltip tooltip={title ?? trust.title} triggerAsChild>
      <span
        className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-1 tw:whitespace-nowrap"
        style={{ color: level === 'community' ? 'var(--ds-text-muted)' : 'var(--ds-accent-text)' }}
        role={iconOnly ? 'img' : undefined}
        aria-label={iconOnly ? trust.label : (title ?? trust.title)}
      >
        {level === 'community' ? (
          <span aria-hidden>·</span>
        ) : level === 'org' ? (
          <Building2 aria-hidden size={14} />
        ) : (
          <BadgeCheck aria-hidden size={14} />
        )}
        {!iconOnly && <span>{trust.label}</span>}
      </span>
    </Tooltip>
  )
}
