import { AppLink } from '../patterns/AppLink'
import { AgnesIcon } from '../patterns/icons/AgnesIcon'
import { pinIsActive, pinLabel } from '../features/nav-pins/model'
import type { NavPin } from '../features/nav-pins/types'

interface RailPinnedProps {
  pins: NavPin[]
  pathname: string
  searchStr: string
}

export function RailPinned({ pins, pathname, searchStr }: RailPinnedProps) {
  if (pins.length === 0) return null
  return (
    <div className="rail-nav rail-nav-pinned" role="group" aria-label="Pinned">
      <div className="rail-pinned-hd">Pinned</div>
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
  )
}
