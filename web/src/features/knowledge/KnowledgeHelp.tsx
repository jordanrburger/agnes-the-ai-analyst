import { Button } from '@keboola/design'
import { ArrowRight, Info as InfoIcon } from '@keboola/design/icons'
import { useEffect, useState, type CSSProperties, type ReactNode } from 'react'
import { AppLink, ChoiceList, DialogShell, IconButton, StatusMark, useNarrow } from '../../patterns'
import { KindTile } from '../../patterns/KindTile'
import { AiBeam, useMotionEnv } from '../../patterns/motion'
import { knowledgeStatus } from './KnowledgeStatus'
import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'
import { learnedChecksOn } from './learnedChecks'
import { useBrand } from '../../brand'

type Concept = 'topic' | 'trust' | 'status' | 'review' | 'applies'

const at = (i: number) => ({ '--brain-i': i }) as CSSProperties

function useTyped(text: string, delay = 0) {
  const { reduced } = useMotionEnv()
  const [count, setCount] = useState(reduced ? text.length : 0)
  useEffect(() => {
    if (reduced) {
      setCount(text.length)
      return
    }
    setCount(0)
    let timer = 0
    const start = window.setTimeout(() => {
      timer = window.setInterval(() => {
        setCount((n) => {
          if (n >= text.length) window.clearInterval(timer)
          return Math.min(text.length, n + 2)
        })
      }, 24)
    }, delay)
    return () => {
      window.clearTimeout(start)
      window.clearInterval(timer)
    }
  }, [text, delay, reduced])
  return { shown: text.slice(0, count), done: count >= text.length }
}

function Typed({ text, delay }: { text: string; delay?: number }) {
  const { shown, done } = useTyped(text, delay)
  return (
    <>
      <span aria-hidden>
        {shown}
        {done ? null : <span className="brain-scene__caret" />}
      </span>
      <span className="tw:sr-only">{text}</span>
    </>
  )
}

const status = (tone: Parameters<typeof knowledgeStatus>[0]['tone'], label: string) => (
  <StatusMark {...knowledgeStatus({ tone, label })} />
)

function TopicScene() {
  const [reading, setReading] = useState(true)
  useEffect(() => {
    const t = window.setTimeout(() => setReading(false), 1800)
    return () => window.clearTimeout(t)
  }, [])
  return (
    <AiBeam active={reading} radius={14} className="brain-scene brain-scene--beam">
      <div className="brain-scene--card">
        <div className="brain-scene__head">
          <strong>ARR</strong>
          <span className="brain-scene__pop" style={at(6)}>
            {status('ready', 'Agreed')}
          </span>
        </div>
        <p className="brain-scene__lead">
          <Typed
            text="Annual recurring revenue: the yearly value of active subscriptions."
            delay={150}
          />
        </p>
        <ul className="brain-scene__rows">
          <li className="brain-scene__in" style={at(1)}>
            <KindTile kind="metric" size={24} />
            <span>Definition</span>
            <em>Annual Recurring Revenue</em>
          </li>
          <li className="brain-scene__in" style={at(2)}>
            <KindTile kind="flag" tone="collection" size={24} />
            <span>Decisions</span>
            <em>2 agreed</em>
          </li>
          <li className="brain-scene__in" style={at(3)}>
            <KindTile kind="memory" size={24} />
            <span>Company memory</span>
            <em>3 items</em>
          </li>
          <li className="brain-scene__in" style={at(4)}>
            <KindTile kind="data" size={24} />
            <span>Data</span>
            <em>Revenue recognition</em>
          </li>
        </ul>
      </div>
    </AiBeam>
  )
}

const ladder = (brand: string) =>
  [
    { kind: 'flag', tone: 'collection', label: 'Decisions', note: 'What people agreed' },
    {
      kind: 'metric',
      tone: undefined,
      label: 'Semantic layer',
      note: 'What a number or word means',
    },
    { kind: 'memory', tone: undefined, label: 'Company memory', note: `What ${brand} picked up` },
    { kind: 'doc', tone: undefined, label: 'Documents', note: 'What files say' },
  ] as const

function TrustScene() {
  const brand = useBrand()
  return (
    <ol className="brain-scene brain-scene--ladder">
      {ladder(brand.full).map((step, i) => (
        <li
          key={step.label}
          className="brain-scene__in"
          style={{ '--brain-step': i, '--brain-i': i } as CSSProperties}
        >
          <span className="brain-scene__rank">{i + 1}</span>
          <KindTile kind={step.kind} tone={step.tone} size={28} />
          <span className="brain-scene__step">
            <strong>{step.label}</strong>
            <span>{step.note}</span>
          </span>
        </li>
      ))}
    </ol>
  )
}

const TIMELINE = [
  { tone: 'draft', label: 'Not reviewed', note: 'Nobody has looked at it yet' },
  { tone: 'paused', label: 'Waiting', note: 'Someone has to confirm it' },
  { tone: 'ready', label: 'Agreed', note: 'Agents follow it' },
  { tone: 'nothing-new', label: 'Checked', note: 'Still holds against the data' },
] as const

const timelineFor = (checks: boolean) =>
  checks
    ? TIMELINE.map((t) => (t.label === 'Checked' ? { ...t, label: 'Verified' as const } : t))
    : TIMELINE

function StatusScene({ checks = false }: { checks?: boolean }) {
  return (
    <div className="brain-scene brain-scene--flow">
      <ol className="brain-scene__timeline">
        {timelineFor(checks).map((t, i) => (
          <li key={t.label} className="brain-scene__in" style={at(i)}>
            {status(t.tone, t.label)}
            <em>{t.note}</em>
          </li>
        ))}
      </ol>
      <div className="brain-scene__exits">
        <span className="brain-scene__in" style={at(5)}>
          {status('needs-you', 'Out of date')}
          <em>Something newer replaced it</em>
        </span>
        <span className="brain-scene__in" style={at(6)}>
          {status('failed', 'Conflict')}
          <em>Two items disagree</em>
        </span>
      </div>
    </div>
  )
}

const REVIEW_ROWS = [
  { kind: 'memory', tone: undefined, title: 'Daily active users: two meanings', action: 'Settle' },
  {
    kind: 'flag',
    tone: 'collection',
    title: 'Discounts above 20% need approval',
    action: 'Confirm',
  },
  { kind: 'question', tone: 'page', title: 'Who approves discounts above 30%?', action: 'Answer' },
] as const

function ReviewScene() {
  return (
    <ul className="brain-scene brain-scene--card brain-scene__list">
      {REVIEW_ROWS.map((row, i) => (
        <li key={row.title} className="brain-scene__in" style={at(i)}>
          <KindTile kind={row.kind} tone={row.tone} size={28} />
          <span>{row.title}</span>
          <em className="brain-scene__shine" style={at(i)}>
            {row.action}
          </em>
        </li>
      ))}
    </ul>
  )
}

function AppliesScene() {
  return (
    <div className="brain-scene brain-scene--rings">
      <div className="brain-scene__ring brain-scene__grow" data-ring="company" style={at(0)}>
        <span>Company</span>
        <div className="brain-scene__ring brain-scene__grow" data-ring="group" style={at(2)}>
          <span>Finance team</span>
          <p>
            <Typed text="“Month-end numbers freeze on the third working day.”" delay={700} />
          </p>
        </div>
      </div>
      <div className="brain-scene__ring brain-scene__grow" data-ring="you" style={at(4)}>
        <span>Just you</span>
        <p>Lives in Settings › My memory</p>
      </div>
    </div>
  )
}

interface Step {
  value: Concept
  title: string
  description: string
  explain: string
  glyph: 'library' | 'flag' | 'certified' | 'question' | 'group'
  tag: string
  scene: ReactNode
  link?: { href: string; label: string }
}

const allSteps = (brand: string): readonly Step[] => [
  {
    value: 'topic',
    title: 'One topic, one business idea',
    description: 'Semantic layer, decisions, company memory, data.',
    explain: `A topic gathers one idea in one place: what it means, what people agreed, what ${brand} learned and the data behind it.`,
    glyph: 'library',
    tag: 'Topic',
    scene: <TopicScene />,
    link: { href: '/knowledge/topics', label: 'Browse topics' },
  },
  {
    value: 'trust',
    title: 'What agents follow first',
    description: 'Decisions first, documents last.',
    explain: `When sources disagree, agents follow decisions first, then definitions, then what ${brand} learned, then documents.`,
    glyph: 'flag',
    tag: 'Order of trust',
    scene: <TrustScene />,
    link: { href: '/knowledge/decisions', label: 'See decisions' },
  },
  {
    value: 'status',
    title: 'Every item has a status',
    description: 'From not reviewed to agreed.',
    explain:
      'Agents rely on agreed items. Anything out of date or in conflict is flagged so a person can look.',
    glyph: 'certified',
    tag: 'Status',
    scene: <StatusScene />,
  },
  {
    value: 'review',
    title: 'What needs you',
    description: 'Conflicts, confirmations, questions.',
    explain:
      'Needs review collects what only a person can settle: items that disagree, decisions to confirm and open questions.',
    glyph: 'question',
    tag: 'Needs review',
    scene: <ReviewScene />,
    link: { href: '/knowledge/review', label: 'Open Needs review' },
  },
  {
    value: 'applies',
    title: 'Who it applies to',
    description: 'The company, a group, or just you.',
    explain:
      'Most knowledge applies to the whole company or one team. Notes that are only for you live in Settings › My memory.',
    glyph: 'group',
    tag: 'Applies to',
    scene: <AppliesScene />,
    link: { href: '/knowledge/memory', label: 'Open Company memory' },
  },
]

const stepsFor = (checks: boolean, brand: string): readonly Step[] =>
  checks
    ? allSteps(brand).map((s) =>
        s.value === 'applies'
          ? {
              ...s,
              title: 'Who it reaches',
              tag: 'Reaches',
              explain:
                'Most knowledge reaches the whole company or one team. Notes that are only for you live in Settings › My memory.',
            }
          : s.value === 'status'
            ? { ...s, scene: <StatusScene checks /> }
            : s,
      )
    : allSteps(brand)

export function KnowledgeHelp({ labelled = false }: { labelled?: boolean }) {
  const brand = useBrand()
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState<Concept>('topic')
  const narrow = useNarrow()
  const router = useRouter({ warn: false }) as ReturnType<typeof useRouter> | undefined
  const bootstrap = (router?.options.context as { bootstrap?: Bootstrap } | undefined)?.bootstrap
  const steps = stepsFor(learnedChecksOn(bootstrap), brand.full)
  const step = steps.find((s) => s.value === picked) ?? steps[0]!
  const stage = (
    <section aria-label={step.title} className="brain-stage" data-concept={step.value}>
      <div className="brain-stage__caption" key={`${step.value}-caption`}>
        <span className="brain-stage__eyebrow">{step.tag}</span>
        <h3 className="brain-stage__title">{step.title}</h3>
        <p className="brain-stage__text">{step.explain}</p>
      </div>
      <div className="brain-stage__art" key={step.value}>
        {step.scene}
      </div>
    </section>
  )
  const show = () => {
    setPicked('topic')
    setOpen(true)
  }
  return (
    <>
      {labelled ? (
        <Button type="button" variant="invisible" size="small" onClick={show}>
          <InfoIcon aria-hidden size={16} />
          How Brain works
        </Button>
      ) : (
        <IconButton label="How Brain works" variant="invisible" size="small" onClick={show}>
          <InfoIcon aria-hidden size={16} />
        </IconButton>
      )}
      <DialogShell
        open={open}
        title="How Brain works"
        size="wide"
        onDismiss={() => setOpen(false)}
        actions={
          <>
            {step.link ? (
              <Button asChild variant="secondary">
                <AppLink href={step.link.href}>
                  {step.link.label}
                  <ArrowRight aria-hidden size={14} />
                </AppLink>
              </Button>
            ) : null}
            <Button type="button" onClick={() => setOpen(false)}>
              Got it
            </Button>
          </>
        }
      >
        <div className="make-guide brain-guide">
          <div className="make-guide__side">
            <ChoiceList<Concept>
              label="How Brain works"
              value={picked}
              onChange={setPicked}
              describe="always"
              followHover={!narrow}
              items={steps.map((s) => ({
                value: s.value,
                title: s.title,
                description: s.description,
                leading: <KindTile kind={s.glyph} tone="data" size={32} />,
                detail: narrow ? stage : undefined,
              }))}
            />
          </div>
          {!narrow && stage}
        </div>
      </DialogShell>
    </>
  )
}
