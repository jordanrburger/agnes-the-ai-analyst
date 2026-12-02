import { useState } from 'react'
import { AppLink } from '../patterns/AppLink'
import { AgnesIcon } from '../patterns/icons/AgnesIcon'
import { pinIsActive, pinLabel } from '../features/nav-pins/model'
import type { NavPin } from '../features/nav-pins/types'

const PINNED_COLLAPSED_KEY = 'agnes.rail.pinned.collapsed'

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(PINNED_COLLAPSED_KEY) === '1'
  } catch {
    return false
  }
}

interface RailPinnedProps {
  pins: NavPin[]
  pathname: string
  searchStr: string
}

export function RailPinned({ pins, pathname, searchStr }: RailPinnedProps) {
  const [collapsed, setCollapsed] = useState(readCollapsed)
  if (pins.length === 0) return null
  const toggle = () => {
    const next = !collapsed
    setCollapsed(next)
    try {
      if (next) localStorage.setItem(PINNED_COLLAPSED_KEY, '1')
      else localStorage.removeItem(PINNED_COLLAPSED_KEY)
    } catch {
      return
    }
  }
  return (
    <div
      className={`rail-nav rail-nav-pinned rail-chatsec${collapsed ? ' is-collapsed' : ''}`}
      role="group"
      aria-label="Pinned pages"
    >
      <div className="rail-pinned-hd">
        <button
          type="button"
          className="rail-chatsec-toggle"
          aria-expanded={!collapsed}
          aria-controls="rail-pinned-body"
          onClick={toggle}
        >
          Pinned
          <svg className="rail-chatsec-chev" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="m6 9 6 6 6-6"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      </div>
      <div className="rail-chatsec-body" id="rail-pinned-body">
        {pins.map((pin) => {
          const on = pinIsActive(pin, pathname, searchStr)
          const label = pinLabel(pin)
          return (
            <AppLink
              key={pin.id}
              href={pin.href}
              className={on ? 'rail-i on' : 'rail-i'}
              aria-current={on ? 'page' : undefined}
              aria-label={label}
              title={label}
              data-nav-pin={pin.id}
            >
              <AgnesIcon name="app" active={on} />
              <span className="rail-i-label">{label}</span>
            </AppLink>
          )
        })}
      </div>
    </div>
  )
}
