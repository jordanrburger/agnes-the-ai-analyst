import {
  ChevronDownIcon,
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
import './AgnesSparkle.css'
import './RecordBar.css'

export interface RecordBarPanelToggle {
  open: boolean
  onToggle: () => void
  label?: string
  flag?: boolean
  text?: string
  icon?: ReactNode
  count?: number
  iconOnly?: boolean
  ai?: boolean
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
  panel?: RecordBarPanelToggle | RecordBarPanelToggle[]
  assistant?: ReactNode
  titleMenu?: boolean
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
  assistant,
  titleMenu = false,
}: RecordBarProps) {
  const menuTitle = titleMenu && !titleField && !!menu && menu.length > 0
  const toggles = Array.isArray(panel) ? panel : panel ? [panel] : []
  const iconPanel = !Array.isArray(panel) && panel && !panel.text ? panel : null
  const panelLabel = iconPanel?.label ?? 'Side panel'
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
        {lead && !menuTitle && <span className="record-bar__lead">{lead}</span>}
        {titleField ? (
          <>
            <h1 className="tw:sr-only">{title}</h1>
            <div className="record-bar__field">{titleField}</div>
          </>
        ) : menuTitle && menu ? (
          <div className="record-bar__name record-bar__name--menu">
            <h1 className="tw:sr-only">{title}</h1>
            <OverflowMenu
              label={menuLabel}
              items={menu}
              align="start"
              trigger={
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  className="record-bar__title-button"
                  aria-label={`${title}, ${menuLabel.toLowerCase()}`}
                  title={title}
                >
                  {lead && <span className="record-bar__title-lead">{lead}</span>}
                  <span className="record-bar__title-text">{title}</span>
                  <ChevronDownIcon aria-hidden size={14} />
                </Button>
              }
            />
          </div>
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
        {toggles.map((toggle) =>
          toggle.text && toggle.iconOnly ? (
            <IconButton
              key={toggle.text}
              label={toggle.count ? `${toggle.text}, ${toggle.count} open` : toggle.text}
              variant="invisible"
              size={toggle.count ? 'small' : 'icon-sm'}
              aria-pressed={toggle.open}
              className={toggle.ai ? 'record-bar__panel agnes-ai-button' : 'record-bar__panel'}
              onClick={toggle.onToggle}
            >
              {toggle.icon}
              {toggle.count ? (
                <span className="record-bar__count" aria-hidden>
                  {toggle.count}
                </span>
              ) : null}
              {toggle.flag && !toggle.open && <span className="record-bar__flag" aria-hidden />}
            </IconButton>
          ) : toggle.text ? (
            <Button
              key={toggle.text}
              type="button"
              variant="invisible"
              size="small"
              aria-pressed={toggle.open}
              aria-label={toggle.count ? `${toggle.text}, ${toggle.count} open` : toggle.text}
              className={
                toggle.ai
                  ? 'record-bar__panel record-bar__panel--text agnes-ai-pill'
                  : 'record-bar__panel record-bar__panel--text'
              }
              onClick={toggle.onToggle}
            >
              {toggle.icon}
              <span className="record-bar__label">{toggle.text}</span>
              {toggle.count ? (
                <span className="record-bar__count" aria-hidden>
                  {toggle.count}
                </span>
              ) : null}
              {toggle.flag && !toggle.open && <span className="record-bar__flag" aria-hidden />}
            </Button>
          ) : null,
        )}
        {iconPanel && (
          <IconButton
            label={iconPanel.flag && !iconPanel.open ? `${panelLabel}, new activity` : panelLabel}
            variant="invisible"
            size="icon-sm"
            aria-pressed={iconPanel.open}
            className="record-bar__panel"
            onClick={iconPanel.onToggle}
          >
            <PanelRightIcon aria-hidden size={16} />
            {iconPanel.flag && !iconPanel.open && <span className="record-bar__flag" aria-hidden />}
          </IconButton>
        )}
        {assistant}
        {primaryAction}
        {menu && menu.length > 0 && !menuTitle && (
          <OverflowMenu label={menuLabel} items={menu} variant="invisible" />
        )}
      </div>
    </header>
  )
}
