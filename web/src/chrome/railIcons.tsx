import type { ReactNode } from 'react'
import { AgnesIcon, type AgnesIconName } from '../patterns/icons/AgnesIcon'

const UI_PATHS = {
  settings: (
    <>
      <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  lock: (
    <>
      <rect x="4.5" y="10.5" width="15" height="9.5" rx="2" />
      <path d="M8 10.5V7a4 4 0 0 1 8 0v3.5" />
    </>
  ),
  user: (
    <>
      <circle cx="12" cy="8" r="4" />
      <path d="M4.5 20.5a7.5 7.5 0 0 1 15 0" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4" />
    </>
  ),
  logout: (
    <>
      <path d="M9.5 20.5H6a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2h3.5M15.5 16.5 20 12l-4.5-4.5M20 12H9.5" />
    </>
  ),
  flag: (
    <>
      <path d="M5.5 21V4M5.5 4h11l-2.2 4 2.2 4h-11" />
    </>
  ),
  compass: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="m15.5 8.5-2 5-5 2 2-5z" />
    </>
  ),
  book: (
    <>
      <path d="M12 6.5C10.5 5 8 4.5 4 4.5v13c4 0 6.5.5 8 2 1.5-1.5 4-2 8-2v-13c-4 0-6.5.5-8 2z" />
      <path d="M12 6.5v13" />
    </>
  ),
  sparkle: (
    <>
      <path d="M12 3.5 13.9 9 19.5 12 13.9 15 12 20.5 10.1 15 4.5 12 10.1 9z" />
    </>
  ),
  news: (
    <>
      <rect x="3.5" y="4.5" width="17" height="15" rx="2" />
      <path d="M7.5 9h9M7.5 12.5h9M7.5 16h5" />
    </>
  ),
  keyboard: (
    <>
      <rect x="2.5" y="6" width="19" height="12" rx="2" />
      <path d="M6.5 10h.01M10 10h.01M13.5 10h.01M17 10h.01M7.5 14h9" />
    </>
  ),
  checklist: (
    <>
      <path d="m3.5 6.5 1.8 1.8L8.5 5" />
      <path d="M11.5 7h9M3.5 12.5h5m3 0h9M3.5 18h5m3 0h9" />
    </>
  ),
  chevron: (
    <>
      <path d="m6 9 6 6 6-6" />
    </>
  ),
  tools: (
    <>
      <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z" />
    </>
  ),
} satisfies Record<string, ReactNode>

const AGNES_ALIASES: Record<string, AgnesIconName> = {
  memory: 'memory',
  plug: 'connection',
  database: 'data',
  package: 'data',
  doc: 'file',
  inbox: 'inbox',
  activity: 'activity',
  wallet: 'wallet',
  'shield-check': 'certified',
  users: 'group',
}

export type UiIconName = keyof typeof UI_PATHS | keyof typeof AGNES_ALIASES

export function UiIcon({
  name,
  size = 20,
  className,
}: {
  name: string
  size?: number
  className?: string
}) {
  const cls = ['ui-ico', className].filter(Boolean).join(' ')
  const agnes = AGNES_ALIASES[name]
  if (agnes) return <AgnesIcon name={agnes} size={size} className={cls} />
  const paths = (UI_PATHS as Record<string, ReactNode>)[name]
  if (!paths) return null
  return (
    <svg
      className={cls}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths}
    </svg>
  )
}

export function MenuIcon({ name }: { name: string }) {
  return <UiIcon name={name} size={16} className="rail-menu-ico" />
}

function Glyph({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      {children}
    </svg>
  )
}

const line = { stroke: 'currentColor', strokeWidth: 1.7 } as const
const round = { ...line, strokeLinecap: 'round', strokeLinejoin: 'round' } as const

export const Glyphs = {
  checklist: () => (
    <Glyph>
      <path
        d="m3 6.5 1.8 1.8L8 5"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M11 7h10M3 12.5h5m3 0h10M3 18h5m3 0h10"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
    </Glyph>
  ),
  dots: () => (
    <Glyph>
      <circle cx="5.5" cy="12" r="1.8" fill="currentColor" />
      <circle cx="12" cy="12" r="1.8" fill="currentColor" />
      <circle cx="18.5" cy="12" r="1.8" fill="currentColor" />
    </Glyph>
  ),
  panel: () => (
    <Glyph>
      <rect x="3" y="4.5" width="18" height="15" rx="2.5" {...line} />
      <path d="M9.5 4.5v15" {...line} strokeLinecap="round" />
    </Glyph>
  ),
  menuOpen: () => (
    <Glyph className="rail-collapse-toggle-open">
      <path
        d="M3 6h18M3 12h18M3 18h18"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
      />
    </Glyph>
  ),
  menuClose: () => (
    <Glyph className="rail-collapse-toggle-close">
      <path d="M6 6l12 12M18 6 6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </Glyph>
  ),
  bell: () => (
    <Glyph>
      <path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2H4.5z" {...line} strokeLinejoin="round" />
      <path d="M10 20.5a2 2 0 0 0 4 0" {...line} strokeLinecap="round" />
    </Glyph>
  ),
  exit: () => (
    <Glyph>
      <path d="M19 12H5M11 6l-6 6 6 6" {...round} />
    </Glyph>
  ),
  apps: () => (
    <Glyph>
      <rect x="4" y="4" width="6.5" height="6.5" rx="1.6" {...line} />
      <rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6" {...line} />
      <rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6" {...line} />
      <rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6" {...line} />
    </Glyph>
  ),
  workflows: () => (
    <Glyph>
      <rect x="3.5" y="4" width="6" height="5" rx="1.4" {...line} />
      <rect x="14.5" y="15" width="6" height="5" rx="1.4" {...line} />
      <path d="M9.5 6.5H13a2 2 0 0 1 2 2v1.5M12 9.5v3.5a2 2 0 0 0 2 2h.5" {...round} />
    </Glyph>
  ),
  decisions: () => (
    <Glyph>
      <path d="M5 21V4M5 4h12l-2.5 4.5L17 13H5" {...round} />
    </Glyph>
  ),
  paused: () => (
    <Glyph>
      <rect x="5" y="10.5" width="14" height="9" rx="2" stroke="currentColor" strokeWidth="1.5" />
      <path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" stroke="currentColor" strokeWidth="1.5" />
    </Glyph>
  ),
  userChevron: () => (
    <Glyph className="rail-user-chev">
      <path
        d="M6.5 9.5 12 15l5.5-5.5"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Glyph>
  ),
  help: () => (
    <Glyph>
      <circle cx="12" cy="12" r="9" {...line} />
      <path
        d="M9.6 9.3a2.5 2.5 0 1 1 3.3 2.4c-.6.2-.9.8-.9 1.4v.4"
        {...line}
        strokeLinecap="round"
      />
      <circle cx="12" cy="16.7" r="1" fill="currentColor" />
    </Glyph>
  ),
  adminHome: () => (
    <Glyph>
      <rect x="4" y="4" width="7" height="7" rx="1.6" {...line} />
      <rect x="13" y="4" width="7" height="7" rx="1.6" {...line} />
      <rect x="4" y="13" width="7" height="7" rx="1.6" {...line} />
      <rect x="13" y="13" width="7" height="7" rx="1.6" {...line} />
    </Glyph>
  ),
  docsChevron: () => (
    <Glyph className="rail-help-chev">
      <path
        d="M9.5 5.5 16 12l-6.5 6.5"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Glyph>
  ),
}

const themeStroke = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.8,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const

export const ThemeGlyphs = {
  light: () => (
    <svg viewBox="0 0 24 24" {...themeStroke} aria-hidden="true">
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4" />
    </svg>
  ),
  dark: () => (
    <svg viewBox="0 0 24 24" {...themeStroke} aria-hidden="true">
      <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a7 7 0 1 0 10.5 10.5z" />
    </svg>
  ),
  system: () => (
    <svg viewBox="0 0 24 24" {...themeStroke} aria-hidden="true">
      <rect x="3" y="4" width="18" height="12" rx="2" />
      <path d="M9 20h6M12 16v4" />
    </svg>
  ),
}
