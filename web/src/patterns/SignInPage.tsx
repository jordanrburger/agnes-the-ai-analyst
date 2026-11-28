import { Alert, Button, Separator } from '@keboola/design'
import { useEffect, useRef, useSyncExternalStore, type ReactNode } from 'react'
import { AgentAvatar } from './AgentAvatar'
import { AppLink } from './AppLink'
import { useLogoPlate } from './logoPlate'
import { MetricTile, type MetricTileState } from './MetricTile'
import { Iridescence } from './motion'
import { useMotionEnv } from './motion/motionEnv'
import { useMarquee } from './motion/useMarquee'
import { ResourceChip } from './ResourceChip'
import { SkeletonBlock } from './PageSkeleton'
import './SignInPage.css'

export interface SignInPageProps {
  title: ReactNode
  description?: ReactNode
  note?: ReactNode
  logoSvg?: string
  error?: ReactNode
  footnote?: ReactNode
  loading?: boolean
  view?: string
  children?: ReactNode
}

export function SignInPage({
  title,
  description,
  note,
  logoSvg,
  error,
  footnote,
  loading,
  view,
  children,
}: SignInPageProps) {
  const titleRef = useRef<HTMLHeadingElement | null>(null)
  const shownView = useRef(view)
  useEffect(() => {
    if (view === shownView.current) return
    shownView.current = view
    const active = document.activeElement
    if (active && active !== document.body) return
    titleRef.current?.focus()
  }, [view])
  const wide = useWide()
  const logoSrc = logoSvg ? `data:image/svg+xml;utf8,${encodeURIComponent(logoSvg)}` : null
  const { plate, onLoad } = useLogoPlate(logoSrc)
  const { dark } = useMotionEnv()
  const logoPlate = dark ? (plate === 'dark' ? 'dark' : 'light') : plate
  return (
    <div className={wide ? 'sign-in-page sign-in-page--split' : 'sign-in-page'}>
      {wide ? null : (
        <div className="sign-in-page__backdrop" aria-hidden="true">
          <Iridescence
            fade="none"
            strength={0.82}
            detail={3.4}
            warp={1.3}
            sheen={0.2}
            follow={1.4}
          />
          <div className="sign-in-page__veil" />
        </div>
      )}
      <div className="sign-in-page__panel tailwindcss-preflight">
        {loading ? (
          <SkeletonBlock label="Loading sign-in options" lines={4} />
        ) : (
          <>
            <div className="sign-in-page__head">
              {logoSrc ? (
                <img
                  className="sign-in-page__logo"
                  src={logoSrc}
                  alt=""
                  data-logo-plate={logoPlate ?? undefined}
                  onLoad={onLoad}
                />
              ) : (
                <img
                  className="sign-in-page__orb"
                  src="/static/img/agnes-orb.png"
                  width={44}
                  height={44}
                  alt=""
                />
              )}
              <h1
                ref={titleRef}
                className="sign-in-page__title"
                tabIndex={view === undefined ? undefined : -1}
              >
                {title}
              </h1>
              {description ? <p className="sign-in-page__lead">{description}</p> : null}
              {note ? <p className="sign-in-page__note">{note}</p> : null}
            </div>
            {error ? (
              <Alert variant="error" role="alert">
                {error}
              </Alert>
            ) : null}
            {children}
            {footnote ? <p className="sign-in-page__footnote">{footnote}</p> : null}
          </>
        )}
      </div>
      {wide ? <SignInShowcase /> : null}
    </div>
  )
}

const WIDE = '(min-width: 1024px)'

const wideQuery = () => (typeof window.matchMedia === 'function' ? window.matchMedia(WIDE) : null)

function subscribeWide(onChange: () => void) {
  const query = wideQuery()
  if (!query) return () => undefined
  if (typeof query.addEventListener === 'function') {
    query.addEventListener('change', onChange)
    return () => query.removeEventListener('change', onChange)
  }
  query.addListener(onChange)
  return () => query.removeListener(onChange)
}

function useWide() {
  return useSyncExternalStore(
    subscribeWide,
    () => wideQuery()?.matches ?? false,
    () => false,
  )
}

const MONTHS = ['2026-05', '2026-06', '2026-07', '2026-08', '2026-09', '2026-10', '2026-11']

const REVENUE: MetricTileState = {
  kind: 'ready',
  value: '$482k',
  count: { to: 482, format: (value) => `$${Math.round(value)}k` },
  change: { movement: 'up', tone: 'good', text: '+12% vs last month', short: '+12%' },
  figure: { shape: 'count', values: [318, 344, 361, 352, 398, 430, 482], periods: MONTHS },
}

const WIN_RATE: MetricTileState = {
  kind: 'ready',
  value: '34%',
  change: { movement: 'up', tone: 'good', text: '+4 pt vs last quarter', short: '+4 pt' },
  figure: {
    shape: 'goal',
    values: [27, 29, 30, 32, 34],
    target: 36,
    good: 'up',
    goalText: '94% of the 36% goal',
  },
}

const CUSTOMERS: MetricTileState = {
  kind: 'ready',
  value: '1,284',
  change: { movement: 'up', tone: 'good', text: '+86 this month', short: '+86' },
  figure: { shape: 'trend', values: [1012, 1046, 1090, 1121, 1170, 1198, 1284] },
}

const TEAM = [
  { seed: 'sales-scout', colour: 'amber', shape: 'bean' },
  { seed: 'finance-analyst', colour: 'emerald', shape: 'loaf' },
  { seed: 'support-triage', colour: 'teal', shape: 'pebble' },
] as const

function WorkCards() {
  return (
    <>
      <div className="sign-in-showcase__card sign-in-showcase__card--tile">
        <MetricTile label="Revenue this month" state={REVENUE} source="Example data" shaped />
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__agent">
        <AgentAvatar
          seed="pipeline-digest"
          size={48}
          glass
          state="success"
          look={{ colour: 'cobalt', shape: 'egg' }}
        />
        <div className="sign-in-showcase__agent-text">
          <span className="sign-in-showcase__eyebrow">Agent · 2 min ago</span>
          <span className="sign-in-showcase__agent-name">Pipeline digest</span>
          <span className="sign-in-showcase__agent-what">
            Sent the weekly digest to #sales: 3 deals at risk, 2 ready to close.
          </span>
        </div>
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__card--tile">
        <MetricTile label="Win rate" state={WIN_RATE} source="Example data" shaped />
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__answer">
        <p className="sign-in-showcase__question">Why did churn drop in March?</p>
        <div className="sign-in-showcase__reply">
          <AgentAvatar seed="agnes" kind="default" size={24} />
          <p className="sign-in-showcase__answer-text">
            Fewer annual renewals came due, and support replies got twice as fast.
          </p>
        </div>
        <span className="sign-in-showcase__source">
          <ResourceChip kind="metric" name="Churn rate" size="sm" />
        </span>
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__card--tile">
        <MetricTile label="Active customers" state={CUSTOMERS} source="Example data" shaped />
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__team">
        <span className="sign-in-showcase__team-bots">
          {TEAM.map((bot) => (
            <AgentAvatar
              key={bot.seed}
              seed={bot.seed}
              size={36}
              glass
              state="working"
              look={{ colour: bot.colour, shape: bot.shape }}
            />
          ))}
        </span>
        <span className="sign-in-showcase__agent-text">
          <span className="sign-in-showcase__agent-name">3 agents at work</span>
          <span className="sign-in-showcase__agent-what">Sales, finance and support</span>
        </span>
      </div>
    </>
  )
}

const SHOWCASE_LOOP_MS = 22_000

function SignInShowcase() {
  const { dark } = useMotionEnv()
  const track = useRef<HTMLDivElement | null>(null)
  useMarquee(track, SHOWCASE_LOOP_MS)
  return (
    <aside className="sign-in-showcase" aria-hidden="true">
      <Iridescence
        fade="none"
        follow={0.6}
        strength={dark ? 0.45 : 0.7}
        detail={5}
        warp={1.3}
        sheen={0.2}
      />
      <div className="sign-in-showcase__window">
        <div ref={track} className="sign-in-showcase__track">
          <div className="sign-in-showcase__set">
            <WorkCards />
          </div>
          <div className="sign-in-showcase__set">
            <WorkCards />
          </div>
        </div>
      </div>
    </aside>
  )
}

export function SignInNote({ children }: { children: ReactNode }) {
  return <p className="sign-in-page__text">{children}</p>
}

export function SignInDivider() {
  return <Separator label="or" />
}

export function SignInBackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Button asChild block size="large" variant="invisible">
      <AppLink href={href}>{children}</AppLink>
    </Button>
  )
}
