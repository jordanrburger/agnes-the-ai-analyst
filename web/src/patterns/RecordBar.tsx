import {
  ChevronLeftIcon,
  ChevronRightIcon,
  PanelLeftIcon,
  PanelRightIcon,
} from '@keboola/design/icons'
import { Button } from '@keboola/design'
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
  text?: string
  icon?: ReactNode
  count?: number
}

export interface RecordBarProps {
  back?: { href: string; label: string } | { onClick: () => void; label: string }
  leading?: { open: boolean; onToggle: () => void; label: string }
  crumbs?: { label: string; href: string }[]
  lead?: ReactNode
  title: string
  titleField?: ReactNode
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
  leading,
  crumbs,
  lead,
  title,
  titleField,
  marks,
  secondaryAction,
  tools,
  primaryAction,
  menu,
  menuLabel = 'More actions',
  panel,
}: RecordBarProps) {
  const panelLabel = panel?.label ?? 'Side panel'
  return (
    <header className="record-bar" aria-label={title}>
      {back && 'onClick' in back && (
        <IconButton label={back.label} variant="invisible" size="icon-sm" onClick={back.onClick}>
          <ChevronLeftIcon aria-hidden size={16} />
        </IconButton>
      )}
      {back && 'href' in back && (
        <IconButton label={back.label} variant="invisible" size="icon-sm" asChild>
          <AppLink href={back.href}>
            <ChevronLeftIcon aria-hidden size={16} />
          </AppLink>
        </IconButton>
      )}
      {leading && (
        <IconButton
          label={leading.label}
          variant="invisible"
          size="icon-sm"
          aria-pressed={leading.open}
          className="record-bar__panel"
          onClick={leading.onToggle}
        >
          <PanelLeftIcon aria-hidden size={16} />
        </IconButton>
      )}
      <div className="record-bar__title">
        {crumbs && crumbs.length > 0 && (
          <nav className="record-bar__crumbs" aria-label="Breadcrumb">
            {crumbs.map((crumb) => (
              <span key={crumb.href} className="record-bar__crumb">
                <AppLink href={crumb.href} title={crumb.label}>
                  {crumb.label}
                </AppLink>
                <ChevronRightIcon aria-hidden size={12} className="record-bar__sep" />
              </span>
            ))}
          </nav>
        )}
        {lead && <span className="record-bar__lead">{lead}</span>}
        {titleField ? (
          <>
            <h1 className="tw:sr-only">{title}</h1>
            <div className="record-bar__field">{titleField}</div>
          </>
        ) : (
          <h1 className="record-bar__name" title={title}>
            {title}
          </h1>
        )}
        {marks && <div className="record-bar__marks">{marks}</div>}
      </div>
      <div className="record-bar__actions">
        {secondaryAction && <span className="record-bar__wide">{secondaryAction}</span>}
        {tools && <span className="record-bar__tools record-bar__wide">{tools}</span>}
        {panel?.text && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-pressed={panel.open}
            aria-label={panel.count ? `${panel.text}, ${panel.count} open` : panel.text}
            className="record-bar__panel record-bar__panel--text"
            onClick={panel.onToggle}
          >
            {panel.icon}
            <span className="record-bar__label">{panel.text}</span>
            {panel.count ? (
              <span className="record-bar__count" aria-hidden>
                {panel.count}
              </span>
            ) : null}
            {panel.flag && !panel.open && <span className="record-bar__flag" aria-hidden />}
          </Button>
        )}
        {panel && !panel.text && (
          <IconButton
            label={panel.flag && !panel.open ? `${panelLabel}, new activity` : panelLabel}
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
        {primaryAction}
        {menu && menu.length > 0 && (
          <OverflowMenu label={menuLabel} items={menu} variant="invisible" />
        )}
      </div>
    </header>
  )
}
