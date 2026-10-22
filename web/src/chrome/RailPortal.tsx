import { useLayoutEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import type { Nav } from '../bootstrap'
import { AppRail } from './AppRail'

export function RailPortal({ nav }: { nav: Nav }) {
  const [mount] = useState(() => document.getElementById('agnes-rail'))
  useLayoutEffect(() => {
    mount?.querySelector('[data-rail-placeholder]')?.remove()
  }, [mount])
  return mount ? createPortal(<AppRail nav={nav} />, mount) : null
}
