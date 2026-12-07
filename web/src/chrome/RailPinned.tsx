import { XIcon } from '@keboola/design/icons'
import { useState } from 'react'
import { ConfirmAction } from '../patterns/ConfirmAction'
import { AppLink } from '../patterns/AppLink'
import { AgnesIcon } from '../patterns/icons/AgnesIcon'
import { pinIsActive, pinLabel } from '../features/nav-pins/model'
import type { NavPin } from '../features/nav-pins/types'
import { usePinMutations } from '../features/nav-pins/usePinMutations'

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
  const [asking, setAsking] = useState<NavPin | null>(null)
  const { remove } = usePinMutations()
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
            <div key={pin.id} className="rail-pin-row">
              <AppLink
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
              <button
                type="button"
                className="rail-pin-unpin"
                aria-label={`Unpin ${label}`}
                title="Unpin"
                data-nav-unpin={pin.id}
                onClick={() => setAsking(pin)}
              >
                <XIcon aria-hidden size={14} />
              </button>
            </div>
          )
        })}
      </div>
      <ConfirmAction
        open={asking !== null}
        title={asking ? `Unpin "${pinLabel(asking)}"?` : 'Unpin'}
        body="It leaves your left menu. You can pin it again from the app's menu."
        confirmLabel="Unpin"
        busyLabel="Unpinning…"
        busy={remove.isPending}
        tone="primary"
        onCancel={() => setAsking(null)}
        onConfirm={() => {
          if (!asking) return
          const pin = asking
          remove.mutate(
            {
              id: pin.id,
              target: {
                kind: pin.kind,
                app_slug: pin.app_slug,
                tab_id: pin.kind === 'app_tab' ? pin.tab_id : undefined,
              },
              name: pinLabel(pin),
              undo: false,
            },
            { onSettled: () => setAsking(null) },
          )
        }}
      />
    </div>
  )
}
