import { formatNumber } from './numberFormat'
import { Fragment, type MouseEvent } from 'react'

export interface SectionTab {
  label: string
  href: string
  active: boolean
  /** A stage of the section's pipeline; arrows run between these. */
  chain?: boolean
  /** A number shown next to the label (what is waiting there); hidden at 0. */
  count?: number
}

/** The admin section's tab strip, as `app/web/templates/_admin_tabs.html`
    renders it. The server resolves the tabs (`resolve_section_tabs`) and the
    bootstrap carries them; nothing here decides which tab is active. */
export interface SectionTabsProps {
  items: readonly SectionTab[]
  onSelect?: (tab: SectionTab) => void
}

function isPlainClick(e: MouseEvent) {
  return e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey
}

export function SectionTabs({ items, onSelect }: SectionTabsProps) {
  if (items.length === 0) return null
  const flow = items.some((t) => t.chain)
  return (
    <div className="admin-tabs">
      <nav
        className={flow ? 'tab-strip tab-flow' : 'tab-strip'}
        role="tablist"
        aria-label="Section"
      >
        {items.map((t, i) => {
          const prev = items[i - 1]
          return (
            <Fragment key={t.href}>
              {flow && prev && t.chain && (
                <span className="tab-flow__arrow" aria-hidden="true">
                  →
                </span>
              )}
              {flow && prev && !t.chain && prev.chain && (
                <span className="tab-flow__break" aria-hidden="true" />
              )}
              <a
                className={`tab-strip__item${flow ? ' tab-flow__item' : ''}${t.active ? ' is-active' : ''}`}
                href={t.href}
                role="tab"
                aria-selected={t.active ? 'true' : 'false'}
                onClick={
                  onSelect
                    ? (e) => {
                        if (!isPlainClick(e)) return
                        e.preventDefault()
                        if (!t.active) onSelect(t)
                      }
                    : undefined
                }
              >
                {t.label}
                {t.count ? (
                  <>
                    {' '}
                    <span className="tab-strip__count">{formatNumber(t.count)}</span>
                  </>
                ) : null}
              </a>
            </Fragment>
          )
        })}
      </nav>
    </div>
  )
}
