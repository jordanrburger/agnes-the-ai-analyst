import { useLocation, useRouter } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import type { Bootstrap } from '../../bootstrap'
import { PageSkeleton, SideNav, SideNavPage, type SideNavItem } from '../../patterns'

export type SettingsArea =
  | 'profile'
  | 'notifications'
  | 'connections'
  | 'memory'
  | 'computers'
  | 'access'
  | 'api'

export const SETTINGS_HREF: Record<SettingsArea, string> = {
  profile: '/settings/profile',
  notifications: '/settings/notifications',
  connections: '/settings/connections',
  memory: '/settings/memory',
  computers: '/computers',
  access: '/settings/access',
  api: '/settings/api',
}

const LABELS: Record<SettingsArea, string> = {
  profile: 'Profile',
  notifications: 'Notifications',
  connections: 'Connections',
  memory: 'My memory',
  computers: 'Computers',
  access: 'Access',
  api: 'API & CLI',
}

const ORDER: SettingsArea[] = [
  'profile',
  'notifications',
  'connections',
  'memory',
  'computers',
  'access',
  'api',
]

function shownArea(bootstrap: Bootstrap, area: SettingsArea): boolean {
  if (area === 'memory') return bootstrap.settings?.memory === true
  if (area === 'computers') return bootstrap.nav?.can.can_computers === true
  return true
}

export function settingsNav(bootstrap: Bootstrap, current: SettingsArea): ReactNode {
  const shown = ORDER.filter((area) => shownArea(bootstrap, area))
  const items: SideNavItem[] = shown.map((area) => ({
    id: area,
    label: LABELS[area],
    href: SETTINGS_HREF[area],
    separated: area === 'access',
  }))
  return <SideNav title="Settings" label="Settings areas" items={items} current={current} />
}

function areaOf(pathname: string): SettingsArea {
  const area = ORDER.find((a) => pathname.startsWith(SETTINGS_HREF[a]))
  return area ?? 'profile'
}

export function SettingsPending() {
  const { bootstrap } = useRouter().options.context
  const { pathname } = useLocation()
  return (
    <SideNavPage nav={settingsNav(bootstrap, areaOf(pathname))}>
      <PageSkeleton kind="detail" single />
    </SideNavPage>
  )
}
