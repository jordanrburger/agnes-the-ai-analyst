import { Button, Tooltip } from '@keboola/design'
import { DropdownMenu } from './DropdownMenu'
import type { ReactElement } from 'react'
import type { SharingLevel } from './sharing'
import { ChevronDown, Globe, Lock, Users } from '@keboola/design/icons'

export type AccessLevel = SharingLevel
export type AccessSize = 'cell' | 'inline' | 'panel' | 'header'

export interface AccessMenuItem {
  label: string
  onSelect: () => void
}

export interface AccessCellProps {
  level: AccessLevel
  label: string
  tooltip?: string
  detail?: string
  actionLabel?: string
  onChange?: () => void
  menu?: AccessMenuItem[]
  focusable?: boolean
  size?: AccessSize
}

const ICONS = { private: Lock, groups: Users, everyone: Globe, public: Globe } as const
const ICON_SIZE = 16
const INLINE_ICON_SIZE = 14
const ICON_STROKE = 1.6

function Face({
  level,
  label,
  caret,
  size,
}: {
  level: AccessLevel
  label: string
  caret: boolean
  size: AccessSize
}) {
  const Icon = ICONS[level]
  const iconSize = size === 'inline' ? INLINE_ICON_SIZE : ICON_SIZE
  return (
    <span className="pattern-access-face" data-size={size} data-level={level}>
      <Icon aria-hidden size={iconSize} strokeWidth={ICON_STROKE} className="pattern-access-icon" />
      {label}
      {caret && (
        <ChevronDown
          aria-hidden
          size={ICON_SIZE}
          strokeWidth={ICON_STROKE}
          className="pattern-access-caret"
        />
      )}
    </span>
  )
}

function withTooltip(tooltip: string | undefined, node: ReactElement) {
  return tooltip ? (
    <Tooltip tooltip={tooltip} triggerAsChild>
      {node}
    </Tooltip>
  ) : (
    node
  )
}

export function AccessCell({
  level,
  label,
  tooltip,
  detail,
  actionLabel,
  onChange,
  menu,
  focusable = false,
  size = 'cell',
}: AccessCellProps) {
  const changeable =
    size !== 'inline' && (onChange !== undefined || (menu !== undefined && menu.length > 0))
  let control
  if (!changeable) {
    control = withTooltip(
      tooltip,
      <span
        className={size === 'inline' ? undefined : 'tw:inline-flex'}
        tabIndex={tooltip && focusable ? 0 : undefined}
        aria-label={tooltip && focusable ? actionLabel : undefined}
      >
        <Face level={level} label={label} caret={false} size={size} />
      </span>,
    )
  } else {
    const button = (
      <Button
        type="button"
        variant="invisible"
        size="small"
        className={size === 'cell' ? 'pattern-access-button' : undefined}
        aria-label={actionLabel}
        onClick={onChange}
      >
        <Face level={level} label={label} caret size={size} />
      </Button>
    )
    control =
      menu && menu.length > 0 ? (
        <DropdownMenu>
          <DropdownMenu.Trigger asChild>{withTooltip(tooltip, button)}</DropdownMenu.Trigger>
          <DropdownMenu.Content align="start" data-row-activate-ignore>
            {menu.map((item) => (
              <DropdownMenu.Item key={item.label} onSelect={item.onSelect} asModalTrigger>
                {item.label}
              </DropdownMenu.Item>
            ))}
          </DropdownMenu.Content>
        </DropdownMenu>
      ) : (
        withTooltip(tooltip, button)
      )
  }
  if (!detail) return control
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-col">
      {control}
      <span className="tw:text-xs" style={{ color: 'var(--ds-text-muted)' }}>
        {detail}
      </span>
    </span>
  )
}
