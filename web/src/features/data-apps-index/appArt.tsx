import {
  Activity,
  BarChart3,
  Bot,
  CalendarDays,
  Code,
  Coins,
  Database,
  Landmark,
  LayoutDashboard,
  LifeBuoy,
  LineChart,
  ListChecks,
  Mail,
  Map as MapIcon,
  Megaphone,
  MessageSquare,
  Package,
  Search,
  Shield,
  ShoppingCart,
  Tag,
  TrendingUp,
  UserMinus,
  Users,
} from '@keboola/design/icons'
import type { ComponentType } from 'react'

type IconComponent = ComponentType<{ size?: number; 'aria-hidden'?: boolean; strokeWidth?: number }>

const ICON_RULES: readonly (readonly [RegExp, IconComponent])[] = [
  [/\b(churn|retention|cohort|attrition)/, UserMinus],
  [/\b(sales|revenue|pipeline|deal|win rate|growth)/, TrendingUp],
  [/\b(cost|spend|budget|billing|invoice|expense|finops)/, Coins],
  [/\b(pric|quote|discount|tariff)/, Tag],
  [/\b(support|ticket|helpdesk|help desk|queue)/, LifeBuoy],
  [/\b(onboard|checklist|todo|task|tracker|progress)/, ListChecks],
  [/\b(forecast|planner|planning|scenario|projection)/, LineChart],
  [/\b(nps|survey|feedback|review|comment|poll)/, MessageSquare],
  [/\b(team|roster|people|staff|employee|hr\b|directory)/, Users],
  [/\b(wiki|knowledge|docs?\b|notes|search|library)/, Search],
  [/\b(finance|financial|bi\b|accounting|ledger|bank)/, Landmark],
  [/\b(meeting|calendar|schedule|holiday|agenda|event)/, CalendarDays],
  [/\b(monitor|health|status|alert|uptime|incident|observab)/, Activity],
  [/\b(warehouse|sql|database|dataset|table|etl|pipeline run)/, Database],
  [/\b(map|geo|location|region|store locator)/, MapIcon],
  [/\b(mail|email|newsletter|inbox)/, Mail],
  [/\b(chat|bot|assistant|agent|\bai\b|copilot)/, Bot],
  [/\b(security|audit|compliance|risk|access review)/, Shield],
  [/\b(code|developer|api\b|git\b|deploy|release)/, Code],
  [/\b(shop|order|cart|ecommerce|checkout|retail)/, ShoppingCart],
  [/\b(inventory|stock|logistic|shipping|delivery|supply)/, Package],
  [/\b(marketing|campaign|ads?\b|seo|social)/, Megaphone],
  [/\b(report|chart|metric|kpi|analytics|insight|stats)/, BarChart3],
  [/\b(dashboard|overview|cockpit|console)/, LayoutDashboard],
]

function fold(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
}

export function iconFor(name: string, slug: string, description?: string | null) {
  const primary = fold(`${name} ${slug}`)
  const fromName = ICON_RULES.find(([pattern]) => pattern.test(primary))
  if (fromName) return fromName[1]
  const secondary = fold(description ?? '')
  return ICON_RULES.find(([pattern]) => pattern.test(secondary))?.[1]
}

function shadeOf(text: string): number {
  let hash = 0
  for (const char of text) hash = (hash * 31 + char.charCodeAt(0)) % 100
  return hash
}

const BRAND = 'var(--ds-accent)'

function tint(percent: number, base = 'white'): string {
  return `color-mix(in srgb, ${BRAND} ${percent}%, ${base})`
}

export function initialsOf(name: string): string {
  const [first = '', second = ''] = name.split(/[\s_-]+/).filter(Boolean)
  return (second ? first.charAt(0) + second.charAt(0) : name.slice(0, 2)).toUpperCase()
}

export function AppArt({
  name,
  slug,
  description,
  compact = false,
}: {
  name: string
  slug: string
  description?: string | null
  compact?: boolean
}) {
  const depth = 22 + (shadeOf(slug) % 5) * 5
  const Icon = iconFor(name, slug, description)
  return (
    <span
      style={{
        position: 'relative',
        display: 'grid',
        placeItems: 'center',
        width: '100%',
        height: '100%',
        overflow: 'hidden',
        background: `linear-gradient(135deg, ${tint(depth - 6)}, ${tint(depth + 12)})`,
      }}
    >
      {!compact && (
        <>
          <span
            style={{
              position: 'absolute',
              width: 170,
              height: 170,
              borderRadius: '50%',
              right: -50,
              top: -70,
              background: tint(depth + 6),
              opacity: 0.55,
            }}
          />
          <span
            style={{
              position: 'absolute',
              width: 120,
              height: 120,
              borderRadius: '50%',
              left: -40,
              bottom: -60,
              background: tint(4),
              opacity: 0.8,
            }}
          />
        </>
      )}
      <span
        style={{
          position: 'relative',
          display: 'grid',
          placeItems: 'center',
          width: compact ? 28 : 76,
          height: compact ? 28 : 76,
          borderRadius: compact ? 8 : 22,
          background: 'rgba(255,255,255,0.85)',
          boxShadow: `0 6px 18px ${tint(30, 'transparent')}`,
          color: BRAND,
          fontSize: compact ? 12 : 28,
          fontWeight: 700,
        }}
      >
        {Icon ? <Icon size={compact ? 16 : 38} strokeWidth={1.8} aria-hidden /> : initialsOf(name)}
      </span>
    </span>
  )
}

export function authorCoverUrl(app: {
  cover_url?: string | null
  cover_source?: 'author' | 'rendered' | null
}): string | null {
  return app.cover_source === 'rendered' ? null : (app.cover_url ?? null)
}

export function AppThumb({
  name,
  slug,
  description,
  coverUrl,
  size = 44,
}: {
  name: string
  slug: string
  description?: string | null
  coverUrl?: string | null
  size?: number
}) {
  return (
    <span
      style={{
        display: 'inline-block',
        width: size,
        height: size,
        borderRadius: 10,
        overflow: 'hidden',
        flexShrink: 0,
      }}
    >
      {coverUrl ? (
        <img src={coverUrl} alt="" className="tw:w-full tw:h-full tw:object-cover" />
      ) : (
        <AppArt name={name} slug={slug} description={description} compact />
      )}
    </span>
  )
}
