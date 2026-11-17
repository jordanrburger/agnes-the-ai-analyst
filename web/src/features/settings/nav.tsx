import { useLocation, useRouter } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import type { Bootstrap } from '../../bootstrap'
import { PageSkeleton, SideNav, SideNavPage, type SideNavItem } from '../../patterns'

export type SettingsArea = 'profile' | 'notifications' | 'connections' | 'memory' | 'access' | 'api'

export const SETTINGS_HREF: Record<SettingsArea, string> = {
  profile: '/settings/profile',
  notifications: '/settings/notifications',
  connections: '/settings/connections',
  memory: '/settings/memory',
  access: '/settings/access',
  api: '/settings/api',
}

const LABELS: Record<SettingsArea, string> = {
  profile: 'Profile',
  notifications: 'Notifications',
  connections: 'Connections',
  memory: 'Memory',
  access: 'Access',
  api: 'API & CLI',
}

const ORDER: SettingsArea[] = ['profile', 'notifications', 'connections', 'memory', 'access', 'api']

export function settingsNav(bootstrap: Bootstrap, current: SettingsArea): ReactNode {
  const shown = ORDER.filter((area) => area !== 'memory' || bootstrap.settings?.memory === true)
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
