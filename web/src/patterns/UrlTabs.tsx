import { Tabs, TabsContent } from '@keboola/design'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { useEffect, useRef, useState, type ReactNode } from 'react'

export interface UrlTab {
  id: string
  title: ReactNode
  content: ReactNode
}

export type UrlTabsSource = { param: string } | { hash: true }

export interface UrlTabsProps {
  label: string
  tabs: UrlTab[]
  source: UrlTabsSource
  defaultTab?: string
  rememberKey?: string
  keepMounted?: boolean
  resetParams?: string[]
  aside?: ReactNode
}

function readRemembered(key: string | undefined): string | null {
  if (!key) return null
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeRemembered(key: string | undefined, value: string): void {
  if (!key) return
  try {
    window.localStorage.setItem(key, value)
  } catch {
    return
  }
}

function decodeHash(hash: string): string {
  try {
    return decodeURIComponent(hash.replace(/^#/, ''))
  } catch {
    return ''
  }
}

function urlValue(
  source: UrlTabsSource,
  location: { search: Record<string, unknown>; hash: string },
): string {
  if ('hash' in source) return decodeHash(location.hash)
  const raw = location.search[source.param]
  return raw == null ? '' : String(raw)
}

export function UrlTabs({
  label,
  tabs,
  source,
  defaultTab,
  rememberKey,
  keepMounted = false,
  resetParams = [],
  aside,
}: UrlTabsProps) {
  const router = useRouter()
  const location = useRouterState({ select: (state) => state.location })
  const ids = tabs.map((tab) => tab.id)
  const known = (value: string | null | undefined): value is string =>
    value != null && ids.includes(value)
  const [initial] = useState(() => {
    const remembered = readRemembered(rememberKey)
    if (known(remembered)) return remembered
    if (known(defaultTab)) return defaultTab
    return ids[0] ?? ''
  })
  const last = useRef(initial)
  const fromUrl = urlValue(source, location)
  const isHash = 'hash' in source
  const fallback = known(initial) ? initial : known(defaultTab) ? defaultTab : (ids[0] ?? '')
  let active = fallback
  if (known(fromUrl)) active = fromUrl
  else if (isHash && fromUrl && known(last.current)) active = last.current
  last.current = active

  const mountedHash = useRef(isHash && known(fromUrl) ? fromUrl : '')
  useEffect(() => {
    if (mountedHash.current) document.getElementById(mountedHash.current)?.scrollIntoView()
  }, [])

  const select = (id: string) => {
    if (id === active) return
    writeRemembered(rememberKey, id)
    const { pathname, searchStr, hash } = router.state.location
    let href: string
    if (isHash) {
      href = `${pathname}${searchStr}#${encodeURIComponent(id)}`
    } else {
      const params = new URLSearchParams(searchStr)
      params.set(source.param, id)
      for (const param of resetParams) params.delete(param)
      href = `${pathname}?${params.toString()}${hash ? `#${hash}` : ''}`
    }
    void router.navigate({ href, resetScroll: false, hashScrollIntoView: false })
  }

  if (tabs.length === 0) return null
  const strip = (
    <Tabs
      aria-label={label}
      triggers={tabs.map((tab) => ({ value: tab.id, title: tab.title }))}
      activationMode="manual"
      value={active}
      onValueChange={select}
    >
      {tabs.map((tab) => (
        <TabsContent
          key={tab.id}
          value={tab.id}
          {...(keepMounted ? { forceMount: true, hidden: tab.id !== active } : {})}
        >
          <div className="url-tabs__panel" id={isHash ? tab.id : undefined}>
            {tab.content}
          </div>
        </TabsContent>
      ))}
    </Tabs>
  )
  if (aside === undefined) return strip
  return (
    <div className="url-tabs" data-aside="">
      <div className="url-tabs__aside">{aside}</div>
      {strip}
    </div>
  )
}
