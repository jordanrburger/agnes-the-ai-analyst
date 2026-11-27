import { useLocation, useRouteContext, useRouterState } from '@tanstack/react-router'
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from 'react'
import type { Nav } from '../bootstrap'
import { useRailBell } from '../features/notifications/railBadge'
import { useNavPins } from '../features/nav-pins/useNavPins'
import { useAppMenu } from '../features/app-menu/useAppMenu'
import { appViewPath, pinsBesideSections } from '../features/app-menu/model'
import { pinIsActive } from '../features/nav-pins/model'
import { QuickSearch } from '../features/quick-search/QuickSearch'
import { AppLink } from '../patterns/AppLink'
import { AgnesIcon, type AgnesIconName } from '../patterns/icons/AgnesIcon'
import { AdminRailNav } from './AdminRailNav'
import { railPlaceOf } from './history/model'
import { RailHistory } from './history/RailHistory'
import { attention, useStatusVersion } from './history/sessionStatus'
import { RailAccount } from './RailAccount'
import { RailPinned } from './RailPinned'
import { RailShortcuts } from './RailShortcuts'
import { RailAppMenu } from './RailAppMenu'
import { RailFootCards, useRailCards, usePopover } from './RailCards'
import {
  activeRows,
  holderActiveHref,
  isAdminMode,
  isAdminPage,
  railPlace,
  type RailRow,
} from './railActive'
import { Glyphs, UiIcon } from './railIcons'
import { useRailMenu } from './useRailMenu'
import { useRailTab } from './useRailTab'
import { useHideOnScroll } from './useHideOnScroll'
import { useRailUnread } from './useRailUnread'
import { pluralWord } from '../patterns/pluralize'

const COLLAPSED_KEY = 'agnes.rail.collapsed'
const LAST_APP_URL_KEY = 'agnes.rail.lastAppUrl'
const HOLD_ATTR = 'data-rail-hold'

function storedCollapsed(): boolean {
  try {
    const stored =
      localStorage.getItem(COLLAPSED_KEY) ?? localStorage.getItem(COLLAPSED_KEY + '.app')
    return stored === '1'
  } catch {
    return false
  }
}

function lastAppUrl(fallback: string): string {
  try {
    const last = sessionStorage.getItem(LAST_APP_URL_KEY)
    return last && last.startsWith('/') && !last.startsWith('//') ? last : fallback
  } catch {
    return fallback
  }
}

export function openSearch() {
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true, ctrlKey: true }))
}

function editable(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))
}

function count(n: number, cap: number) {
  return n < cap ? String(n) : `${cap - 1}+`
}

interface RowProps {
  id?: string
  href: string
  on: boolean
  icon: ReactNode
  label: string
  className?: string
  children?: ReactNode
  ariaLabel?: string
  hint?: string
  extra?: Record<string, string | boolean | undefined>
  onClick?: (e: ReactMouseEvent<HTMLAnchorElement>) => void
  linkRef?: (el: HTMLElement | null) => void
}

function Row({
  id,
  href,
  on,
  icon,
  label,
  className,
  children,
  ariaLabel,
  hint,
  extra,
  onClick,
  linkRef,
}: RowProps) {
  return (
    <AppLink
      ref={linkRef}
      onClick={onClick}
      id={id}
      href={href}
      className={['rail-i', className, on ? 'on' : ''].filter(Boolean).join(' ')}
      aria-current={on ? 'page' : undefined}
      aria-label={ariaLabel}
      {...extra}
    >
      {icon}
      <span className="rail-i-label" data-hint={hint || undefined}>
        {label}
      </span>
      {children}
    </AppLink>
  )
}

const icon = (name: AgnesIconName, on: boolean) => <AgnesIcon name={name} active={on} />

export function AppRail({ nav }: { nav: Nav }) {
  const { pathname, searchStr } = useLocation()
  const place = railPlace(pathname, searchStr)
  const adminMode = isAdminMode(nav, place)
  const adminPage = isAdminPage(nav, place)
  const on = activeRows(nav, place)
  const is = (row: RailRow) => on.has(row)
  const navRef = useRef<HTMLElement>(null)
  const menus = useRailMenu(navRef, pathname + searchStr)
  const tabRef = useRef<HTMLSpanElement>(null)
  useRailTab(navRef, tabRef)
  useHideOnScroll(navRef, pathname + searchStr)
  const [collapsed, setCollapsed] = useState(storedCollapsed)
  const [held, setHeld] = useState(false)
  const [navOpen, setNavOpen] = useState(false)
  const can = nav.can
  const named = can.named_browse_destinations === true
  const knowledge = can.knowledge_enabled === true
  const bell = useRailBell(nav.bell)
  useRailUnread(can.can_notifications === true)
  const navPinsOn = useRouteContext({
    from: '__root__',
    select: (context) => context.bootstrap?.switches?.agent_data_app_access === true,
  })
  const navPins = useNavPins(navPinsOn)
  const appMenu = useAppMenu(navPinsOn)
  const inShortcut =
    navPinsOn &&
    ((appMenu.data?.sections ?? []).some((section) => pathname === appViewPath(section.app_slug)) ||
      (navPins.data?.pins ?? []).some((pin) => pinIsActive(pin, pathname, searchStr)))
  const shortcutSections = appMenu.data?.sections ?? []
  const shortcutPins = pinsBesideSections(navPins.data?.pins ?? [], shortcutSections)
  const pinnedTabs = new Set(
    shortcutPins
      .filter((pin) => pin.kind === 'app_tab')
      .map((pin) => `${pin.app_slug}\n${pin.tab_id ?? ''}`),
  )
  if (inShortcut) {
    on.delete('apps')
    on.delete('artifacts')
  }
  const bellNews = can.can_notifications === true && (bell.needs_you_new || bell.updates_unread)
  const lookNext = can.look_next === true
  const askUnified = !adminMode && can.can_chat === true && can.home_dashboard === true
  const sectioned = can.home_dashboard === true
  const review = nav.memory_review ?? null
  const reviewHint = review
    ? `${review.ready} ${pluralWord(review.ready, 'proposal', 'proposals')} ready to decide`
    : ''
  const holderOn = holderActiveHref(nav.holders, pathname)
  const history = can.can_chat === true && !named
  const chats = menus.menu('chats')
  const flyoutPanel = useRef<HTMLDivElement | null>(null)
  const [agentUnread, setAgentUnread] = useState(false)
  useStatusVersion()
  const chatsAttention = attention()
  const topbar = nav.style === 'topbar'
  const [wide, setWide] = useState(() => window.matchMedia('(min-width: 1025px)').matches)
  useEffect(() => {
    const query = window.matchMedia('(min-width: 1025px)')
    const apply = () => setWide(query.matches)
    query.addEventListener('change', apply)
    return () => query.removeEventListener('change', apply)
  }, [])
  const tucked = topbar && wide
  const setMenuOpen = menus.setOpen
  const closeMenus = useCallback(() => setMenuOpen(null), [setMenuOpen])
  const cards = useRailCards(nav, pathname, adminPage, closeMenus)
  const overflowPanel = useRef<HTMLDivElement>(null)
  const placeOverflow = useCallback(() => {
    closeMenus()
    const panel = overflowPanel.current
    const toggle = document.getElementById('rail-overflow-toggle')
    const rail = navRef.current
    if (!panel || !toggle || !rail) return
    const r = toggle.getBoundingClientRect()
    panel.style.top = `${Math.round(rail.getBoundingClientRect().bottom + 6)}px`
    panel.style.right = `${Math.round(Math.max(12, window.innerWidth - r.right))}px`
  }, [closeMenus])
  const overflow = usePopover(placeOverflow)

  const toggleCollapsed = () => {
    const next = held ? false : !collapsed
    setHeld(false)
    setCollapsed(next)
    try {
      localStorage.setItem(COLLAPSED_KEY, next ? '1' : '0')
    } catch {
      return
    }
  }

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 1025px)')
    const apply = () =>
      setHeld(document.documentElement.getAttribute(HOLD_ATTR) === 'collapsed' && desktop.matches)
    apply()
    const observer = new MutationObserver(apply)
    observer.observe(document.documentElement, { attributes: true, attributeFilter: [HOLD_ATTR] })
    desktop.addEventListener('change', apply)
    return () => {
      observer.disconnect()
      desktop.removeEventListener('change', apply)
    }
  }, [])

  useEffect(() => {
    navRef.current?.dispatchEvent(new CustomEvent('agnes:rail-collapse'))
  }, [collapsed, held])

  useEffect(() => {
    setNavOpen(false)
  }, [pathname, searchStr])

  const shown = useRouterState({ select: (state) => state.resolvedLocation })
  const leaving = useRouteContext({
    from: '__root__',
    select: (context) => context.gate?.state === 'leave',
  })
  const shownUrl = shown ? shown.pathname + shown.searchStr : null
  const shownAdmin = shown ? isAdminPage(nav, railPlace(shown.pathname, shown.searchStr)) : true
  useEffect(() => {
    if (!shownUrl || leaving || shownAdmin) return
    try {
      sessionStorage.setItem(LAST_APP_URL_KEY, shownUrl)
    } catch {
      return
    }
  }, [shownUrl, leaving, shownAdmin])

  useEffect(() => {
    const narrow = window.matchMedia('(max-width: 1024px)')
    const root = document.documentElement
    const rail = navRef.current
    if (!rail) return
    const publish = () => {
      if (rail.classList.contains('is-nav-open')) return
      if (narrow.matches) {
        const height = rail.getBoundingClientRect().height
        const top = parseFloat(getComputedStyle(rail).top) || 0
        root.style.setProperty('--rail-bar-h', `${height}px`)
        root.style.setProperty('--rail-bar-bottom', `${top + height}px`)
      } else {
        root.style.removeProperty('--rail-bar-h')
        root.style.removeProperty('--rail-bar-bottom')
      }
    }
    const closeOnWide = (e: MediaQueryListEvent) => {
      if (!e.matches) setNavOpen(false)
    }
    publish()
    const resize = typeof ResizeObserver === 'function' ? new ResizeObserver(publish) : null
    resize?.observe(rail, { box: 'border-box' })
    narrow.addEventListener('change', publish)
    narrow.addEventListener('change', closeOnWide)
    return () => {
      resize?.disconnect()
      narrow.removeEventListener('change', publish)
      narrow.removeEventListener('change', closeOnWide)
    }
  }, [])

  useEffect(() => {
    if (!navOpen) return
    const shown = requestAnimationFrame(() => {
      navRef.current
        ?.querySelector('.rail-app-shortcuts [aria-current="page"]')
        ?.scrollIntoView?.({ block: 'nearest' })
    })
    const onClick = (e: MouseEvent) => {
      const target = e.target as Element | null
      if (navRef.current?.contains(target) || target?.closest('dialog')) return
      setNavOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      if (document.querySelector('dialog[open]')) return
      setNavOpen(false)
    }
    document.addEventListener('click', onClick)
    document.addEventListener('keydown', onKey)
    return () => {
      cancelAnimationFrame(shown)
      document.removeEventListener('click', onClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [navOpen])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return
      const mod = e.metaKey || e.ctrlKey
      if (mod && !e.altKey && !e.shiftKey && e.key === '\\' && !adminMode) {
        e.preventDefault()
        toggleCollapsed()
      } else if (mod && e.shiftKey && !e.altKey && e.code === 'KeyO' && can.can_chat) {
        if (document.querySelector('dialog[open]')) return
        e.preventDefault()
        if (askUnified) openSearch()
        else document.getElementById('new-chat')?.click()
      } else if (e.key === '?' && !mod && !e.altKey && !editable(e.target)) {
        if (document.querySelector('dialog[open]')) return
        e.preventDefault()
        menus.setOpen('help')
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  useEffect(() => {
    const onUpdated = (e: Event) => {
      if (!(e instanceof CustomEvent) || !e.detail) return
      const detail = e.detail as {
        rows?: { unread?: boolean }[]
        channels?: { channels?: { unread: number }[] }[]
      }
      setAgentUnread(
        (detail.rows ?? []).some((row) => row.unread) ||
          (detail.channels ?? []).some((group) => (group.channels ?? []).some((c) => c.unread > 0)),
      )
    }
    document.addEventListener('agnes:agent-conversations-updated', onUpdated)
    return () => document.removeEventListener('agnes:agent-conversations-updated', onUpdated)
  }, [])

  useEffect(() => {
    const panel = flyoutPanel.current
    if (!panel) return
    if (!chats.isOpen) {
      panel.style.top = ''
      return
    }
    const top = document.getElementById('nav-chats')?.getBoundingClientRect().top ?? 16
    const maxH = Math.min(560, window.innerHeight - 32)
    panel.style.top = `${Math.max(16, Math.min(top, window.innerHeight - 16 - maxH))}px`
  }, [chats.isOpen])

  const overflowRows = !!can.can_chat || !!can.can_agent_profiles
  const iconMode = !adminMode && !topbar && (collapsed || held)
  const navClass = [
    'rail',
    adminMode ? 'rail-admin-mode' : '',
    topbar ? 'rail-topbar' : '',
    named ? 'rail-flat' : '',
    iconMode ? 'rail-icon-mode' : '',
    navOpen ? 'is-nav-open' : '',
  ]
    .filter(Boolean)
    .join(' ')

  const agentsHint = nav.agent_attention
    ? `${nav.agent_attention} ${pluralWord(nav.agent_attention, 'schedule needs', 'schedules need')} you`
    : ''
  const workflowsRow = can.can_workflows ? (
    <Row
      id="nav-workflows"
      href="/workflows"
      on={is('workflows')}
      icon={<Glyphs.workflows />}
      label="Workflows"
    />
  ) : null
  const peopleRow = can.can_people ? (
    <Row
      id="nav-people"
      href="/people"
      on={is('people')}
      icon={icon('group', is('people'))}
      label="People"
      extra={tucked ? { role: 'menuitem' } : undefined}
    />
  ) : null
  const agentsRow = (
    <Row
      id="nav-agents"
      href="/agents"
      on={is('agents')}
      icon={icon('agents', is('agents'))}
      label="Agents"
      hint={agentsHint}
      ariaLabel={agentsHint ? `Agents — ${agentsHint}` : undefined}
      extra={tucked ? { role: 'menuitem' } : undefined}
    >
      {nav.agent_attention ? (
        <span className="rail-i-attn" aria-hidden="true" title={agentsHint}>
          {count(nav.agent_attention, 10)}
        </span>
      ) : null}
    </Row>
  )
  const chatsRow = can.can_chat ? (
    <Row
      id="nav-chats"
      href="/chats"
      on={is('chats')}
      icon={icon('chats', is('chats'))}
      label="Chats"
      className={named ? undefined : 'rail-i--collapsed-only'}
      linkRef={chats.trigger.ref}
      extra={{
        'data-chats-flyout-trigger': '',
        role: tucked ? 'menuitem' : undefined,
        'data-attention': chatsAttention > 0 ? String(chatsAttention) : undefined,
        ...(history
          ? {
              'aria-haspopup': 'dialog',
              'aria-expanded': chats.isOpen,
              'aria-controls': 'rail-history-panel',
            }
          : {}),
      }}
      onClick={(e) => {
        if (!history || !iconMode) return
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
        e.preventDefault()
        e.stopPropagation()
        chats.trigger.onClick(e)
      }}
    />
  ) : null
  const searchRow = (
    <button
      type="button"
      className={
        askUnified
          ? 'rail-i rail-search-row rail-search-row--shown rail-search-row--field'
          : 'rail-i rail-search-row'
      }
      id="rail-search-trigger"
      aria-haspopup="dialog"
      aria-controls="agnes-search"
      aria-keyshortcuts="Meta+K Control+K"
      onClick={openSearch}
    >
      <AgnesIcon name="search" />
      <span className="rail-i-label" data-shortcut-label="search" data-shortcut-text="⌘K">
        {askUnified ? 'Ask or search' : 'Search'}
      </span>
      <kbd className="rail-i-kbd rail-i-kbd--hover" aria-hidden="true" data-search-shortcut>
        ⌘K
      </kbd>
    </button>
  )
  const inboxRow = can.can_notifications ? (
    <Row
      id="nav-notifications"
      href="/inbox"
      on={is('inbox')}
      icon={icon('inbox', is('inbox'))}
      label="Inbox"
      ariaLabel={bell.label || 'Inbox'}
    >
      {bell.needs_you ? (
        <span
          className={[
            'rail-i-attn',
            bell.needs_you_new ? '' : 'is-quiet',
            bell.needs_you > 99 ? 'is-wide' : '',
          ]
            .filter(Boolean)
            .join(' ')}
          data-rail-badge="notifications"
          aria-hidden="true"
          title={`${bell.needs_you} ${pluralWord(bell.needs_you, 'item needs', 'items need')} you`}
        >
          {count(bell.needs_you, 100)}
        </span>
      ) : bell.updates_unread ? (
        <span className="rail-i-dot" data-rail-dot="notifications" aria-hidden="true" />
      ) : null}
    </Row>
  ) : null

  return (
    <nav
      ref={navRef}
      className={navClass}
      aria-label={adminMode ? 'Admin' : 'Primary'}
      data-rail-context={adminPage ? 'admin' : 'app'}
      data-brand-short={nav.brand.short}
    >
      <div className="rail-logo-row">
        <AppLink className="rail-logo" href={nav.home} aria-label="Home">
          <RailLogo nav={nav} adminMode={adminMode} />
        </AppLink>
        <button
          type="button"
          className={
            askUnified
              ? 'rail-toggle rail-search-icon rail-search-icon--row'
              : 'rail-toggle rail-search-icon'
          }
          data-search-trigger
          aria-haspopup="dialog"
          aria-controls="agnes-search"
          aria-label={askUnified ? 'Ask or search' : 'Search'}
          aria-keyshortcuts="Meta+K Control+K"
          onClick={openSearch}
        >
          <AgnesIcon name="search" />
          <span
            className="rail-icon-tip"
            aria-hidden="true"
            data-shortcut-label="search"
            data-shortcut-text="⌘K"
          >
            {askUnified ? 'Ask or search' : 'Search'}
          </span>
        </button>
        {adminMode ? null : (
          <button
            type="button"
            className="rail-toggle"
            id="rail-toggle"
            aria-expanded={!iconMode}
            aria-label={iconMode ? 'Expand navigation' : 'Collapse navigation'}
            aria-keyshortcuts="Meta+Backslash Control+Backslash"
            onClick={(e) => {
              toggleCollapsed()
              if (e.detail !== 0) e.currentTarget.blur()
            }}
          >
            <Glyphs.panel />
            <span
              className="rail-toggle-tip"
              aria-hidden="true"
              data-shortcut-label="toggle"
              data-shortcut-text="⌘\"
            >
              Expand navigation
            </span>
            <span
              className="rail-icon-tip"
              aria-hidden="true"
              data-shortcut-label="toggle"
              data-shortcut-text="⌘\"
            >
              Collapse navigation
            </span>
          </button>
        )}
      </div>
      <button
        type="button"
        className={[
          'rail-collapse-toggle',
          bellNews ? 'has-unread' : '',
          bellNews && !bell.needs_you_new ? 'is-quiet' : '',
          agentUnread ? 'has-agent-unread' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        id="rail-collapse-toggle"
        aria-expanded={navOpen}
        aria-controls="rail-collapsible"
        aria-label={
          navOpen
            ? 'Close menu'
            : (bellNews ? 'Menu — new notifications' : 'Menu') +
              (agentUnread ? ' — unread agent messages' : '')
        }
        onClick={() => {
          if (navOpen) menus.setOpen(null)
          setNavOpen(!navOpen)
        }}
      >
        <Glyphs.menuOpen />
        <Glyphs.menuClose />
      </button>
      <div className="rail-collapsible" id="rail-collapsible">
        {adminMode && nav.admin ? (
          <>
            <div className="rail-nav rail-nav-top">
              <AppLink
                className="rail-i rail-exit"
                id="rail-back"
                href={lastAppUrl(nav.home)}
                data-rail-back=""
              >
                <Glyphs.exit />
                <span className="rail-i-label">Exit admin</span>
              </AppLink>
              {searchRow}
            </div>
            <AdminRailNav admin={nav.admin} path={pathname} />
          </>
        ) : (
          <>
            <div className="rail-nav rail-nav-top">
              {askUnified ? searchRow : null}
              {can.home_dashboard ? (
                <Row
                  id="nav-home"
                  href="/dashboard"
                  on={is('home')}
                  icon={icon('home', is('home'))}
                  label="Home"
                />
              ) : null}
              {can.can_chat ? (
                <Row
                  id="new-chat"
                  href="/chat"
                  className={askUnified ? 'rail-i--unified-hidden' : undefined}
                  on={is('new-chat')}
                  icon={icon('new-chat', is('new-chat'))}
                  label="New chat"
                  extra={{ 'aria-keyshortcuts': 'Shift+Meta+O Shift+Control+O' }}
                >
                  <kbd
                    className="rail-i-kbd rail-i-kbd--hover"
                    aria-hidden="true"
                    data-shortcut-key="new-chat"
                  >
                    ⇧⌘O
                  </kbd>
                </Row>
              ) : null}
              {lookNext ? null : inboxRow}
              {askUnified ? null : searchRow}
              {lookNext ? inboxRow : null}
              {!tucked && (named || !lookNext || sectioned) ? chatsRow : null}
              {!tucked && named && can.can_agent_profiles && !sectioned ? agentsRow : null}
              {!tucked && named && !sectioned ? peopleRow : null}
            </div>
            <div
              className={
                sectioned
                  ? 'rail-nav rail-nav-browse rail-nav--sectioned'
                  : 'rail-nav rail-nav-browse'
              }
            >
              {!tucked && can.can_agent_profiles && (sectioned || (lookNext && !named))
                ? agentsRow
                : null}
              {!tucked && (sectioned || (lookNext && !named)) ? peopleRow : null}
              {can.can_artifacts ? (
                <Row
                  id="nav-artifacts"
                  href="/artifacts"
                  on={is('artifacts')}
                  icon={icon('artifacts', is('artifacts'))}
                  label="Artifacts"
                />
              ) : null}
              {can.data_apps && !(can.can_artifacts && can.apps_in_artifacts) ? (
                <Row
                  id="nav-apps"
                  href="/apps"
                  on={is('apps')}
                  icon={<Glyphs.apps />}
                  label="Apps"
                />
              ) : null}
              {sectioned ? workflowsRow : null}
              {sectioned ? <div className="rail-gap" aria-hidden="true" /> : null}
              {can.can_company_decisions && !knowledge ? (
                <Row
                  id="nav-decisions"
                  href="/decisions"
                  on={is('decisions')}
                  icon={<Glyphs.decisions />}
                  label="Decisions"
                />
              ) : null}
              {review ? (
                <Row
                  id="nav-improvement"
                  href="/admin/improvement"
                  on={is('improvement')}
                  icon={icon('memory', is('improvement'))}
                  label="Improvement"
                  ariaLabel={review.ready ? `Improvement, ${reviewHint}` : undefined}
                >
                  {review.ready ? (
                    <span className="rail-i-count" aria-hidden="true" title={reviewHint}>
                      {count(review.ready, 100)}
                    </span>
                  ) : null}
                </Row>
              ) : null}
              {sectioned ? null : workflowsRow}
              {!tucked && !lookNext && can.can_agent_profiles && !named && !sectioned
                ? agentsRow
                : null}
              {!tucked && !lookNext && !named && !sectioned ? peopleRow : null}
              {named ? (
                <>
                  <Row
                    id="nav-marketplace"
                    href="/marketplace"
                    on={is('marketplace')}
                    icon={icon('marketplace', is('marketplace'))}
                    label="Marketplace"
                  />
                  <Row
                    id="nav-data-packages"
                    href="/data-packages"
                    on={is('data-packages')}
                    icon={icon('data', is('data-packages'))}
                    label="Data packages"
                  />
                  {knowledge ? null : (
                    <Row
                      id="nav-memory"
                      href="/memory"
                      on={is('memory')}
                      icon={icon('memory', is('memory'))}
                      label="Memory"
                    />
                  )}
                </>
              ) : null}
              {knowledge ? null : (
                <Row
                  id="nav-artefacts"
                  href="/library"
                  on={is('library')}
                  icon={icon('library', is('library'))}
                  label="Library"
                />
              )}
              {knowledge ? (
                <Row
                  id="nav-knowledge"
                  href="/knowledge"
                  on={is('knowledge')}
                  icon={icon('library', is('knowledge'))}
                  label="Brain"
                />
              ) : null}
              {can.rail_library_bands && !named ? (
                <>
                  {can.plugins_destination ? null : (
                    <Row
                      id="nav-marketplace"
                      href="/library?scope=available"
                      on={is('marketplace')}
                      icon={icon('marketplace', is('marketplace'))}
                      label="Marketplace"
                    />
                  )}
                  <Row
                    id="nav-data-packages"
                    href={knowledge ? '/library?view=data' : '/library?section=data_package'}
                    on={is('data-packages')}
                    icon={icon('data', is('data-packages'))}
                    label="Data packages"
                  />
                  {knowledge ? null : (
                    <Row
                      id="nav-memory"
                      href="/library?section=memory_domain"
                      on={is('memory')}
                      icon={icon('memory', is('memory'))}
                      label="Memory"
                    />
                  )}
                </>
              ) : null}
              {can.can_wallet && !can.home_dashboard ? (
                <Row
                  id="nav-wallet"
                  href="/wallet"
                  on={is('wallet')}
                  icon={icon('wallet', is('wallet'))}
                  label="Wallet"
                />
              ) : null}
              {can.plugins_destination && !named ? (
                <Row
                  id="nav-plugins"
                  href="/plugins"
                  on={is('plugins')}
                  icon={icon('plugin', is('plugins'))}
                  label="Plugins"
                />
              ) : null}
              {!tucked && lookNext && !named && !sectioned ? chatsRow : null}
              {named && !can.home_dashboard ? (
                <>
                  <div className="rail-divider" aria-hidden="true" />
                  <Row
                    id="nav-activity"
                    href="/me/activity"
                    on={is('activity')}
                    icon={icon('activity', is('activity'))}
                    label="Activity center"
                  />
                </>
              ) : null}
            </div>
            {navPinsOn && !adminMode && (shortcutSections.length > 0 || shortcutPins.length > 0) ? (
              <RailShortcuts place={`${pathname}${searchStr}`}>
                <RailAppMenu
                  sections={shortcutSections}
                  pathname={pathname}
                  searchStr={searchStr}
                  iconMode={iconMode && wide}
                  pinnedTabs={pinnedTabs}
                />
                <RailPinned pins={shortcutPins} pathname={pathname} searchStr={searchStr} />
              </RailShortcuts>
            ) : null}
            {history ? (
              <RailHistory
                nav={nav}
                place={{ ...railPlaceOf(pathname, searchStr), pathname, searchStr }}
                iconMode={iconMode}
                flyout={{
                  open: chats.isOpen,
                  rootRef: chats.root,
                  panelRef: (el) => {
                    flyoutPanel.current = el
                    chats.panel.ref(el)
                  },
                  onLinkClick: chats.close,
                }}
              />
            ) : null}
            {!nav.user.admin && nav.user.admin_paused ? (
              <div className="rail-admin">
                <AppLink
                  className="rail-i rail-i--muted"
                  href="/settings/access#admin-mode"
                  title="Admin mode is paused for this browser — you're running on your explicit grants. Click to resume."
                >
                  <Glyphs.paused />
                  <span className="rail-i-label">Admin paused</span>
                </AppLink>
              </div>
            ) : null}
            {can.can_review_memory && !review ? (
              <div className="rail-admin">
                <Row
                  id="nav-improvement"
                  href="/admin/improvement"
                  on={is('improvement')}
                  icon={<UiIcon name="memory" size={18} />}
                  label="Improvement"
                />
              </div>
            ) : null}
            {(nav.holders ?? []).map((holder) => (
              <div className="rail-admin" key={holder.href}>
                <Row
                  href={holder.href}
                  on={holderOn === holder.href}
                  icon={<UiIcon name={holder.icon} size={18} />}
                  label={holder.label}
                />
              </div>
            ))}
          </>
        )}
        <div
          className={`rail-overflow${overflow.className}`}
          id="rail-overflow"
          ref={overflow.wrap}
          hidden={topbar && !overflowRows}
          onMouseLeave={overflow.onMouseLeave}
        >
          <button
            type="button"
            className={`rail-i rail-overflow-toggle${is('chats') || is('agents') ? ' on' : ''}`}
            id="rail-overflow-toggle"
            ref={overflow.toggle}
            aria-expanded={overflow.isOpen}
            aria-label="More navigation items"
            {...(topbar && overflowRows
              ? { 'aria-haspopup': 'true' as const, 'aria-controls': 'rail-overflow-panel' }
              : {})}
            onClick={topbar ? overflow.onToggle : undefined}
          >
            <Glyphs.dots />
          </button>
          <div
            className="rail-overflow-panel"
            id="rail-overflow-panel"
            role="menu"
            ref={overflowPanel}
          >
            {tucked ? (
              <>
                {chatsRow}
                {can.can_agent_profiles ? agentsRow : null}
                {peopleRow}
              </>
            ) : null}
          </div>
        </div>
      </div>
      <div className="rail-foot">
        <RailFootCards nav={nav} cards={cards} />
        <RailAccount nav={nav} path={pathname} adminPage={adminPage} menus={menus} cards={cards} />
      </div>
      <span className="rail-tab" ref={tabRef} aria-hidden="true" hidden />
      <QuickSearch />
    </nav>
  )
}

function RailLogo({ nav, adminMode }: { nav: Nav; adminMode: boolean }) {
  const { brand } = nav
  if (brand.logo) {
    return (
      <>
        <span className="rail-logo-full">
          <img src={brand.logo} alt="" />
        </span>
        <span className="rail-logo-mark" aria-hidden="true">
          {brand.logo_mark ? (
            <img src={brand.logo_mark} alt="" />
          ) : (
            <span className="rail-logo-mono">{brand.name.trim().charAt(0).toUpperCase()}</span>
          )}
        </span>
      </>
    )
  }
  return (
    <>
      <img
        className="rail-orb"
        src={brand.orb}
        width={32}
        height={32}
        decoding="async"
        alt=""
        aria-hidden="true"
      />
      <span className="rail-logo-txt">
        {adminMode ? (
          <>
            <span className="rail-logo-name">Admin</span>
          </>
        ) : (
          <>
            <span className="rail-logo-name">{brand.name}</span>
            {brand.instance && brand.instance !== brand.name ? (
              <span className="rail-logo-sub">{brand.instance}</span>
            ) : null}
          </>
        )}
      </span>
    </>
  )
}
