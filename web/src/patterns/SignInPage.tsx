import { Alert, Button, Separator } from '@keboola/design'
import { ArchiveIcon, Building2Icon, KeyRoundIcon, ShieldCheckIcon } from '@keboola/design/icons'
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { AgentAvatar } from './AgentAvatar'
import { AppLink } from './AppLink'
import { contrast, useLogoInk, useLogoPlate, type Rgb } from './logoPlate'
import { MetricTile, type MetricTileState } from './MetricTile'
import { Iridescence } from './motion'
import { useMotionEnv } from './motion/motionEnv'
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
  scene?: SignInScene
  children?: ReactNode
}

export type SignInScene = 'work' | 'welcome' | 'secure' | 'away'

export function SignInPage({
  title,
  description,
  note,
  logoSvg,
  error,
  footnote,
  loading,
  view,
  scene = 'work',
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
  const ink = useLogoInk(logoSrc)
  const { dark } = useMotionEnv()
  const page = useRef<HTMLDivElement | null>(null)
  const [surface, setSurface] = useState<Rgb | null>(null)
  useEffect(() => {
    const node = page.current
    if (!node || !dark || !logoSrc) return
    const style = getComputedStyle(node)
    setSurface(
      cssColourRgb(wide ? style.backgroundColor : style.getPropertyValue('--ds-surface').trim()),
    )
  }, [wide, dark, logoSrc])
  const logoPlate = dark
    ? ink && surface && contrast(ink, surface) >= PLAIN_LOGO_CONTRAST
      ? null
      : 'light'
    : plate
  return (
    <div ref={page} className={wide ? 'sign-in-page sign-in-page--split' : 'sign-in-page'}>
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
      {wide ? <SignInShowcase scene={scene} /> : null}
    </div>
  )
}

const PLAIN_LOGO_CONTRAST = 4.5

function cssColourRgb(colour: string): Rgb | null {
  if (!colour) return null
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  if (!ctx) return null
  ctx.fillStyle = colour
  ctx.fillRect(0, 0, 1, 1)
  try {
    const [r = 0, g = 0, b = 0, a = 0] = ctx.getImageData(0, 0, 1, 1).data
    return a ? [r, g, b] : null
  } catch {
    return null
  }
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

function FactCard({ icon, title, text }: { icon: ReactNode; title: string; text: string }) {
  return (
    <div className="sign-in-showcase__card sign-in-showcase__fact">
      <span className="sign-in-showcase__fact-icon">{icon}</span>
      <span className="sign-in-showcase__agent-text">
        <span className="sign-in-showcase__agent-name">{title}</span>
        <span className="sign-in-showcase__agent-what">{text}</span>
      </span>
    </div>
  )
}

function AgentCard({
  seed,
  colour,
  shape,
  eyebrow,
  name,
  text,
  state = 'idle',
}: {
  seed: string
  colour: string
  shape: string
  eyebrow: string
  name: string
  text: string
  state?: 'idle' | 'working' | 'success'
}) {
  return (
    <div className="sign-in-showcase__card sign-in-showcase__agent">
      <AgentAvatar seed={seed} size={44} glass state={state} look={{ colour, shape }} />
      <div className="sign-in-showcase__agent-text">
        <span className="sign-in-showcase__eyebrow">{eyebrow}</span>
        <span className="sign-in-showcase__agent-name">{name}</span>
        <span className="sign-in-showcase__agent-what">{text}</span>
      </div>
    </div>
  )
}

function WelcomeCards() {
  return (
    <>
      <div className="sign-in-showcase__card sign-in-showcase__answer">
        <p className="sign-in-showcase__question">What did we sell last week?</p>
        <div className="sign-in-showcase__reply">
          <AgentAvatar seed="agnes" kind="default" size={24} />
          <p className="sign-in-showcase__answer-text">
            Ask in plain words. Agnes reads your team’s data and answers with its sources.
          </p>
        </div>
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__chips">
        <span className="sign-in-showcase__agent-name">Your team’s data, ready to ask</span>
        <span className="sign-in-showcase__chip-row">
          <ResourceChip kind="data" name="Sales" size="sm" />
          <ResourceChip kind="data" name="Finance" size="sm" />
          <ResourceChip kind="data" name="Support" size="sm" />
        </span>
      </div>
      <AgentCard
        seed="welcome-analyst"
        colour="violet"
        shape="cloud"
        eyebrow="Meet your agents"
        name="They do the routine work"
        text="Agents prepare reports, watch your numbers and tell you when something changes."
        state="success"
      />
      <div className="sign-in-showcase__card sign-in-showcase__chips">
        <span className="sign-in-showcase__agent-name">Knowledge your team shares</span>
        <span className="sign-in-showcase__chip-row">
          <ResourceChip kind="collection" name="Playbooks" size="sm" />
          <ResourceChip kind="metric" name="Churn rate" size="sm" />
          <ResourceChip kind="skill" name="Weekly review" size="sm" />
        </span>
      </div>
      <div className="sign-in-showcase__card sign-in-showcase__card--tile">
        <MetricTile label="Revenue this month" state={REVENUE} source="Example data" shaped />
      </div>
    </>
  )
}

function SecureCards() {
  return (
    <>
      <FactCard
        icon={<KeyRoundIcon />}
        title="A reset link works once"
        text="It stops working once you have used it to set a new password."
      />
      <FactCard
        icon={<ShieldCheckIcon />}
        title="You only see what you’re granted"
        text="Every request is checked against your groups."
      />
      <AgentCard
        seed="secure-agent"
        colour="teal"
        shape="pebble"
        eyebrow="Agents"
        name="Never more access than you"
        text="An agent you build can never see more than you can."
      />
      <FactCard
        icon={<Building2Icon />}
        title="Your organization decides who gets in"
        text="Administrators choose the sign-in methods and which groups can use this workspace."
      />
    </>
  )
}

function AwayCards() {
  return (
    <>
      <div className="sign-in-showcase__card sign-in-showcase__away-head">
        <span className="sign-in-showcase__agent-name">While you’re away</span>
        <span className="sign-in-showcase__agent-what">
          Agents can keep working on a schedule. For example:
        </span>
      </div>
      <AgentCard
        seed="pipeline-digest"
        colour="cobalt"
        shape="egg"
        eyebrow="Example · Mondays at 8:00"
        name="Pipeline digest"
        text="Sends the week’s deals at risk to #sales."
      />
      <AgentCard
        seed="finance-analyst"
        colour="emerald"
        shape="loaf"
        eyebrow="Example · 1st of each month"
        name="Finance close"
        text="Checks the books and flags anything that doesn’t add up."
      />
      <AgentCard
        seed="support-triage"
        colour="teal"
        shape="pebble"
        eyebrow="Example · Every hour"
        name="Support triage"
        text="Sorts new tickets and routes the urgent ones."
        state="working"
      />
      <FactCard
        icon={<ArchiveIcon />}
        title="Everything stays where you left it"
        text="Your chats, artifacts and agents are here when you sign back in."
      />
    </>
  )
}

const SCENE_CARDS: Record<SignInScene, () => ReactNode> = {
  work: WorkCards,
  welcome: WelcomeCards,
  secure: SecureCards,
  away: AwayCards,
}

function SignInShowcase({ scene }: { scene: SignInScene }) {
  const { dark } = useMotionEnv()
  const Cards = SCENE_CARDS[scene]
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
        <div className="sign-in-showcase__track">
          <div className="sign-in-showcase__set">
            <Cards />
          </div>
          <div className="sign-in-showcase__set">
            <Cards />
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
