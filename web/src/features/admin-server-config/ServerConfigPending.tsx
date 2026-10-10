import { useLocation, useRouter } from '@tanstack/react-router'
import { SettingsPending } from '../../patterns/settingsParts'
import { BASE, HISTORY_HREF, navFor } from './model'
import { useServerConfig } from './useServerConfig'

function currentArea(pathname: string): string {
  if (pathname === HISTORY_HREF) return 'history'
  const area = pathname.slice(BASE.length + 1)
  return area === '' ? 'overview' : area
}

export function ServerConfigPending() {
  const { api } = useRouter().options.context
  const { settings, overview } = useServerConfig(api)
  const { pathname } = useLocation()
  return (
    <SettingsPending
      nav={settings.data ? navFor(settings.data, overview.data, currentArea(pathname)) : undefined}
    />
  )
}
