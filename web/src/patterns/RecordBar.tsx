import { ChevronLeftIcon, PanelRightIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AppLink } from './AppLink'
import { IconButton } from './IconButton'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import './RecordBar.css'

export interface RecordBarPanelToggle {
  open: boolean
  onToggle: () => void
  label?: string
  flag?: boolean
}

export interface RecordBarProps {
  back?: { href: string; label: string }
  lead?: ReactNode
  title: string
  marks?: ReactNode
  secondaryAction?: ReactNode
  tools?: ReactNode
  primaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
  panel?: RecordBarPanelToggle
}

export function RecordBar({
  back,
  lead,
  title,
  marks,
  secondaryAction,
  tools,
  primaryAction,
  menu,
  menuLabel = 'More actions',
  panel,
}: RecordBarProps) {
  const panelLabel = panel?.label ?? 'Panel'
  return (
    <header className="record-bar">
      {back && (
        <IconButton label={back.label} variant="invisible" size="icon-sm" asChild>
          <AppLink href={back.href}>
            <ChevronLeftIcon aria-hidden size={16} />
          </AppLink>
        </IconButton>
      )}
      <div className="record-bar__title">
        {lead && <span className="record-bar__lead">{lead}</span>}
        <h1 className="record-bar__name" title={title}>
          {title}
        </h1>
        {marks && <div className="record-bar__marks">{marks}</div>}
      </div>
      <div className="record-bar__actions">
        {secondaryAction && <span className="record-bar__wide">{secondaryAction}</span>}
        {tools && <span className="record-bar__tools record-bar__wide">{tools}</span>}
        {primaryAction}
        {menu && menu.length > 0 && (
          <OverflowMenu label={menuLabel} items={menu} variant="invisible" />
        )}
        {panel && (
          <IconButton
            label={
              panel.open ? `Hide ${panelLabel.toLowerCase()}` : `Show ${panelLabel.toLowerCase()}`
            }
            variant="invisible"
            size="icon-sm"
            aria-pressed={panel.open}
            className="record-bar__panel"
            onClick={panel.onToggle}
          >
            <PanelRightIcon aria-hidden size={16} />
            {panel.flag && !panel.open && <span className="record-bar__flag" aria-hidden />}
          </IconButton>
        )}
      </div>
    </header>
  )
}
