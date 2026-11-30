import { imageSource } from '../../patterns/settings'
import type { SettingsView } from '../../patterns/settingsParts'
import { inUse } from './copy'

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

const BUILT_IN_TAB_ICON = '/static/img/agnes-orb.png'

function tabIconSource(value: unknown): string {
  const href = text(value)
  if (!href) return BUILT_IN_TAB_ICON
  if (href.toLowerCase().startsWith('data:') || href.includes('://')) return href
  return `/static/${href.replace(/^\/+/, '')}`
}

function PreviewImage({ src, size }: { src: string; size: number }) {
  return (
    <img
      src={src}
      alt=""
      width={size}
      height={size}
      style={{ objectFit: 'contain', flexShrink: 0, verticalAlign: 'middle' }}
    />
  )
}

export function BrandPreview({ view }: { view: SettingsView }) {
  const brand = text(view('instance.brand')) || 'Agnes'
  const name = text(view('instance.name')) || (inUse('instance.name', view) ?? brand)
  const short = text(view('instance.brand_short')) || brand
  const credit = text(view('instance.copyright'))
  const hasLogo = text(view('instance.logo_svg')) !== ''
  const mark = hasLogo ? imageSource(view('instance.logo_mark_svg')) : null
  const initial = brand.charAt(0).toUpperCase()
  const tabIcon = tabIconSource(view('instance.favicon'))
  const folder = inUse('instance.workspace_dir', view) ?? ''
  return (
    <details
      open
      className="tw:p-2 tw:mb-2 tw:rounded-md tw:border tw:border-dashed tw:border-border"
      aria-label="Where these names appear"
    >
      <summary className="tw:cursor-pointer tw:text-sm tw:mb-2">
        <strong>Preview where these names appear</strong>{' '}
        <span className="tw:text-muted-foreground tw:text-xs">· updates as you type</span>
      </summary>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fill, minmax(118px, 1fr))',
          gap: 8,
        }}
      >
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:px-2 tw:py-1.5 tw:rounded-md tw:border tw:border-border tw:bg-background tw:text-xs tw:min-w-0 tw:break-words">
          <p className="tw:m-0 tw:text-xs tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            Browser tab
          </p>
          <p className="tw:m-0 tw:truncate" title={name}>
            <PreviewImage src={tabIcon} size={16} /> {name}
          </p>
        </div>
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:px-2 tw:py-1.5 tw:rounded-md tw:border tw:border-border tw:bg-background tw:text-xs tw:min-w-0 tw:break-words">
          <p className="tw:m-0 tw:text-xs tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            Side menu
          </p>
          <p className="tw:m-0">
            <strong>{hasLogo ? '[your logo]' : brand}</strong>
          </p>
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{name}</p>
          {hasLogo && (
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
              Collapsed: {mark ? <PreviewImage src={mark} size={20} /> : <strong>{initial}</strong>}
            </p>
          )}
        </div>
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:px-2 tw:py-1.5 tw:rounded-md tw:border tw:border-border tw:bg-background tw:text-xs tw:min-w-0 tw:break-words">
          <p className="tw:m-0 tw:text-xs tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            Sign-in page
          </p>
          <p className="tw:m-0">
            <strong>{name}</strong>
          </p>
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            {credit ? `Operated by ${credit}` : 'No “Operated by” line'}
          </p>
        </div>
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:px-2 tw:py-1.5 tw:rounded-md tw:border tw:border-border tw:bg-background tw:text-xs tw:min-w-0 tw:break-words">
          <p className="tw:m-0 tw:text-xs tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            Home page
          </p>
          <p className="tw:m-0">
            {brand} is your team's AI workspace.{short !== brand ? ` Call me ${short}.` : ''}
          </p>
        </div>
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:px-2 tw:py-1.5 tw:rounded-md tw:border tw:border-border tw:bg-background tw:text-xs tw:min-w-0 tw:break-words">
          <p className="tw:m-0 tw:text-xs tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            Footer
          </p>
          <p className="tw:m-0">
            {brand}
            {credit ? ` · Deployed by ${credit}` : ''}
          </p>
        </div>
        <div className="tw:flex tw:flex-col tw:gap-0.5 tw:px-2 tw:py-1.5 tw:rounded-md tw:border tw:border-border tw:bg-background tw:text-xs tw:min-w-0 tw:break-words">
          <p className="tw:m-0 tw:text-xs tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            Analyst's computer
          </p>
          <p className="tw:m-0">
            <code>{folder}</code>
          </p>
        </div>
      </div>
    </details>
  )
}
