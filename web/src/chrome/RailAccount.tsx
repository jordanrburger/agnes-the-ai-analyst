import { useState, type KeyboardEvent, type ReactNode } from 'react'
import type { Nav } from '../bootstrap'
import { AppLink } from '../patterns/AppLink'
import { RailFooter } from './RailFooter'
import type { RailCards } from './RailCards'
import { Glyphs, MenuIcon, ThemeGlyphs } from './railIcons'
import type { useRailMenu } from './useRailMenu'
import { initialsAvatarsOn, PersonAvatar } from '../patterns/PersonAvatar'

type Menus = ReturnType<typeof useRailMenu>
type ThemeChoice = 'light' | 'dark' | 'system'

interface AgnesTheme {
  apply: (choice: ThemeChoice, persist: boolean) => void
  current: () => ThemeChoice
}

declare global {
  interface Window {
    __agnesTheme?: AgnesTheme
    AgnesIssueReport?: { open: () => void }
  }
}

function MenuLink({
  href,
  icon,
  active,
  className,
  id,
  children,
}: {
  href: string
  icon: string
  active?: boolean
  className: string
  id?: string
  children: ReactNode
}) {
  return (
    <AppLink
      id={id}
      className={[className, 'has-ico', active ? 'is-active' : ''].filter(Boolean).join(' ')}
      role="menuitem"
      href={href}
    >
      <MenuIcon name={icon} />
      <span>{children}</span>
    </AppLink>
  )
}

const THEMES: Array<{ choice: ThemeChoice; label: string; title: string }> = [
  { choice: 'light', label: 'Light', title: 'Light' },
  { choice: 'dark', label: 'Dark', title: 'Dark' },
  { choice: 'system', label: 'System', title: 'Match system setting' },
]

function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>(
    () => window.__agnesTheme?.current() ?? 'system',
  )
  const choose = (next: ThemeChoice, focus: HTMLElement | null) => {
    window.__agnesTheme?.apply(next, true)
    setChoice(next)
    focus?.focus()
  }
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]
    if (!step) return
    e.preventDefault()
    e.stopPropagation()
    const at = THEMES.findIndex((t) => t.choice === choice)
    const next = THEMES[(at + step + THEMES.length) % THEMES.length]!
    choose(next.choice, e.currentTarget.querySelector(`[data-theme-choice="${next.choice}"]`))
  }
  return (
    <div
      className="app-theme-toggle"
      id="themeToggle"
      role="group"
      aria-label="Theme"
      onKeyDown={onKeyDown}
    >
      <span className="app-theme-toggle-label">
        <MenuIcon name="sun" />
        Theme
      </span>
      <div className="app-theme-toggle-options">
        {THEMES.map(({ choice: value, label, title }) => {
          const Glyph = ThemeGlyphs[value]
          const on = value === choice
          return (
            <button
              key={value}
              type="button"
              role="menuitemradio"
              aria-checked={on}
              tabIndex={on ? 0 : -1}
              data-theme-choice={value}
              className={['app-theme-toggle-btn', on ? 'is-active' : ''].filter(Boolean).join(' ')}
              aria-label={label}
              title={title}
              onClick={(e) => {
                e.stopPropagation()
                choose(value, null)
              }}
            >
              <Glyph />
            </button>
          )
        })}
      </div>
    </div>
  )
}

function openShortcuts() {
  const dialog = document.getElementById('rail-shortcuts') as HTMLDialogElement | null
  if (!dialog || dialog.open || typeof dialog.showModal !== 'function') return
  const onClick = (e: MouseEvent) => {
    const target = e.target as Element
    if (target === dialog || target.closest('[data-rail-shortcuts-close]')) dialog.close()
  }
  dialog.addEventListener('click', onClick)
  dialog.addEventListener(
    'close',
    () => {
      dialog.removeEventListener('click', onClick)
      document.getElementById('railHelpTrigger')?.focus()
    },
    { once: true },
  )
  dialog.showModal()
}

export function RailAccount({
  nav,
  path,
  adminPage,
  menus,
  cards,
}: {
  nav: Nav
  path: string
  adminPage: boolean
  menus: Menus
  cards: RailCards
}) {
  const { user, can, brand } = nav
  const account = menus.menu('account')
  const help = menus.menu('help')
  const who = user.name || user.email
  return (
    <div className="rail-account">
      <div className={`app-user-menu rail-user-menu${account.rootClass}`} id="userMenu">
        <button
          type="button"
          className="app-user-menu-trigger rail-user"
          id="userMenuTrigger"
          aria-label={`Account — ${who}${user.admin ? ', admin' : ''}`}
          aria-haspopup="menu"
          aria-controls="userMenuPanel"
          {...account.trigger}
        >
          {initialsAvatarsOn() ? (
            <PersonAvatar
              aria-hidden
              user={{ name: user.name, email: user.email, picture: user.picture }}
              size={24}
            />
          ) : user.picture ? (
            <img src={user.picture} alt="" className="app-avatar-img" />
          ) : (
            <span className="app-avatar" aria-hidden="true">
              {who.slice(0, 2).toUpperCase()}
            </span>
          )}
          <span className="rail-user-txt">
            <span className="rail-user-name">
              <b>{who}</b>
            </span>
          </span>
          <Glyphs.userChevron />
        </button>
        <div
          className="app-user-menu-panel"
          id="userMenuPanel"
          role="menu"
          aria-labelledby="userMenuTrigger"
          {...account.panel}
        >
          <div className="app-user-menu-header">
            {user.name ? (
              <div className="app-user-menu-name">
                <span className="app-user-menu-name-txt">{user.name}</span>
                {user.admin ? <span className="app-user-menu-role">Admin</span> : null}
              </div>
            ) : null}
            <div className="app-user-menu-email">
              {user.email}
              {user.admin && !user.name ? <span className="app-user-menu-role">Admin</span> : null}
            </div>
          </div>
          {user.admin ? (
            <>
              <MenuLink
                className="app-user-menu-item"
                icon="settings"
                href="/admin"
                id="rail-admin-link"
                active={adminPage}
              >
                Admin
              </MenuLink>
              <div className="app-user-menu-sep" role="separator" />
            </>
          ) : user.admin_paused ? (
            <>
              <MenuLink
                className="app-user-menu-item is-state"
                icon="lock"
                href="/settings/access#admin-mode"
                id="rail-admin-link"
              >
                Admin paused <span className="app-user-menu-hint">Resume in Settings</span>
              </MenuLink>
              <div className="app-user-menu-sep" role="separator" />
            </>
          ) : null}
          <MenuLink
            className="app-user-menu-item"
            icon="user"
            href="/settings/profile"
            active={path.startsWith('/settings') || path.startsWith('/computers')}
          >
            Settings
          </MenuLink>
          <MenuLink
            className="app-user-menu-item"
            icon="activity"
            href="/me/activity"
            active={path.startsWith('/me/activity')}
          >
            Your activity
          </MenuLink>
          {nav.can.can_wallet && nav.can.home_dashboard ? (
            <MenuLink
              className="app-user-menu-item"
              icon="wallet"
              href="/wallet"
              id="nav-wallet"
              active={path === '/wallet' || path.startsWith('/wallet/')}
            >
              Wallet
            </MenuLink>
          ) : null}
          <div className="app-user-menu-sep" role="separator" />
          <ThemeToggle />
          <div className="app-user-menu-sep" role="separator" />
          <a className="app-user-menu-item has-ico" role="menuitem" href={nav.logout}>
            <MenuIcon name="logout" />
            <span>Sign out</span>
          </a>
        </div>
      </div>
      <div className={`rail-help${help.rootClass}`} id="railHelpMenu">
        <button
          type="button"
          className="rail-i rail-help-trigger"
          id="railHelpTrigger"
          aria-haspopup="menu"
          aria-controls="railHelpPanel"
          aria-keyshortcuts="?"
          {...help.trigger}
        >
          <Glyphs.help />
          <span className="rail-i-label" data-shortcut-text="?">
            Help
          </span>
          <span className="rail-icon-tip" aria-hidden="true" data-shortcut-text="?">
            Help
          </span>
        </button>
        <div
          className="rail-help-panel"
          id="railHelpPanel"
          role="menu"
          aria-label="Help and support"
          {...help.panel}
        >
          {can.can_report_issue ? (
            <>
              <button
                type="button"
                className="rail-help-item has-ico"
                role="menuitem"
                id="rail-report-issue"
                onClick={() => {
                  help.close()
                  window.AgnesIssueReport?.open()
                }}
              >
                <MenuIcon name="flag" />
                <span>Report a problem</span>
              </button>
              <MenuLink
                className="rail-help-item"
                icon="inbox"
                href="/me/issues"
                active={path.startsWith('/me/issues')}
              >
                My reports
              </MenuLink>
              <div className="rail-help-sep" role="separator" />
            </>
          ) : null}
          <MenuLink
            className="rail-help-item"
            icon="compass"
            href="/documentation/getting-started"
            active={path === '/documentation/getting-started'}
          >
            How {brand.short} works
          </MenuLink>
          <MenuLink
            className="rail-help-item"
            icon="plug"
            href={can.connect_page ? '/connect' : '/home#connect'}
            active={can.connect_page ? path.startsWith('/connect') : undefined}
            id="nav-connect"
          >
            {can.connect_page
              ? `Use ${brand.short} in your AI tool`
              : `Take ${brand.short} to your tools`}
          </MenuLink>
          {can.can_agnes_features ? (
            <>
              <MenuLink
                className="rail-help-item"
                icon="book"
                href="/features"
                active={
                  path === '/features' ||
                  (path.startsWith('/features/') && !path.startsWith('/features/whats-new'))
                }
              >
                {brand.short} features
              </MenuLink>
              <MenuLink
                className="rail-help-item"
                icon="sparkle"
                href="/features/whats-new"
                active={path.startsWith('/features/whats-new')}
              >
                What’s new
              </MenuLink>
            </>
          ) : (
            <>
              <MenuLink
                className="rail-help-item"
                icon="book"
                href="/documentation"
                active={path.startsWith('/documentation') && !path.startsWith('/documentation/api')}
              >
                Documentation
              </MenuLink>
              <MenuLink
                className="rail-help-item"
                icon="sparkle"
                href="/whats-new"
                active={path.startsWith('/whats-new')}
              >
                What’s new
              </MenuLink>
            </>
          )}
          {can.can_news ? (
            <MenuLink
              className="rail-help-item"
              icon="news"
              href="/news"
              active={path.startsWith('/news')}
            >
              News
            </MenuLink>
          ) : null}
          {user.admin ? (
            <MenuLink
              className="rail-help-item"
              icon="doc"
              href="/documentation/api"
              id="rail-api-docs"
              active={path.startsWith('/documentation/api')}
            >
              API docs
            </MenuLink>
          ) : null}
          <button
            type="button"
            className="rail-help-item has-ico rail-help-shortcuts"
            role="menuitem"
            id="rail-shortcuts-open"
            aria-haspopup="dialog"
            aria-controls="rail-shortcuts"
            onClick={() => {
              help.close()
              openShortcuts()
            }}
          >
            <MenuIcon name="keyboard" />
            <span>Keyboard shortcuts</span>
          </button>
          {cards.setupPending ? (
            cards.setupCard || path === '/admin' ? (
              <button
                type="button"
                className="rail-help-item has-ico"
                role="menuitem"
                id="rail-show-setup"
                aria-controls={cards.setupCard ? 'rail-setupchain-panel' : 'admin-setup'}
                onClick={(e) => {
                  e.stopPropagation()
                  help.close()
                  cards.showSetup()
                }}
              >
                <MenuIcon name="checklist" />
                <span>Show setup steps</span>
              </button>
            ) : null
          ) : cards.getStarted ? (
            <button
              type="button"
              className="rail-help-item has-ico"
              role="menuitem"
              id="rail-restart-onboarding"
              onClick={() => {
                help.close()
                cards.restartJourney(true)
              }}
            >
              <MenuIcon name="checklist" />
              <span>Restart getting started</span>
            </button>
          ) : null}
          {nav.can.look_next ? (
            <>
              <a
                className="rail-help-item has-ico"
                role="menuitem"
                id="rail-privacy"
                {...(nav.footer?.privacy_url
                  ? { href: nav.footer.privacy_url, target: '_blank', rel: 'noopener' }
                  : { href: '/privacy', 'data-open-modal': 'privacy-modal' })}
              >
                <MenuIcon name="lock" />
                <span>Privacy</span>
              </a>
              {nav.user.admin ? (
                <>
                  <div className="rail-help-sep rail-help-foot-sep" role="separator" />
                  <RailFooter />
                </>
              ) : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}
