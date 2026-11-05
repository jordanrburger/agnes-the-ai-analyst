import { Button } from '@keboola/design'
import { ArrowRight, Info as InfoIcon } from '@keboola/design/icons'
import { useState, type CSSProperties, type ReactNode } from 'react'
import { AppLink, ChoiceList, DialogShell, IconButton, StatusMark, useNarrow } from '../../patterns'
import { KindTile } from '../../patterns/KindTile'
import { knowledgeStatus } from './KnowledgeStatus'

type Concept = 'topic' | 'trust' | 'status' | 'review' | 'applies'

const status = (tone: Parameters<typeof knowledgeStatus>[0]['tone'], label: string) => (
  <StatusMark {...knowledgeStatus({ tone, label })} />
)

function TopicScene() {
  return (
    <div className="brain-scene brain-scene--card">
      <div className="brain-scene__head">
        <strong>ARR</strong>
        {status('ready', 'Agreed')}
      </div>
      <p className="brain-scene__lead">
        Annual recurring revenue: the yearly value of active subscriptions.
      </p>
      <ul className="brain-scene__rows">
        <li>
          <KindTile kind="metric" size={24} />
          <span>Definition</span>
          <em>Annual Recurring Revenue</em>
        </li>
        <li>
          <KindTile kind="flag" tone="collection" size={24} />
          <span>Decisions</span>
          <em>2 agreed</em>
        </li>
        <li>
          <KindTile kind="memory" size={24} />
          <span>Learned</span>
          <em>3 items</em>
        </li>
        <li>
          <KindTile kind="data" size={24} />
          <span>Data</span>
          <em>Revenue recognition</em>
        </li>
      </ul>
    </div>
  )
}

const LADDER = [
  { kind: 'flag', tone: 'collection', label: 'Decisions', note: 'What people agreed' },
  { kind: 'metric', tone: undefined, label: 'Definitions', note: 'What a number or word means' },
  { kind: 'memory', tone: undefined, label: 'Learned', note: 'What Agnes picked up' },
  { kind: 'doc', tone: undefined, label: 'Documents', note: 'What files say' },
] as const

function TrustScene() {
  return (
    <ol className="brain-scene brain-scene--ladder">
      {LADDER.map((step, i) => (
        <li key={step.label} style={{ '--brain-step': i } as CSSProperties}>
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

function StatusScene() {
  return (
    <div className="brain-scene brain-scene--flow">
      <ol className="brain-scene__timeline">
        {TIMELINE.map((t) => (
          <li key={t.label}>
            {status(t.tone, t.label)}
            <em>{t.note}</em>
          </li>
        ))}
      </ol>
      <div className="brain-scene__exits">
        <span>
          {status('needs-you', 'Out of date')}
          <em>Something newer replaced it</em>
        </span>
        <span>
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
      {REVIEW_ROWS.map((row) => (
        <li key={row.title}>
          <KindTile kind={row.kind} tone={row.tone} size={28} />
          <span>{row.title}</span>
          <em>{row.action}</em>
        </li>
      ))}
    </ul>
  )
}

function AppliesScene() {
  return (
    <div className="brain-scene brain-scene--rings">
      <div className="brain-scene__ring" data-ring="company">
        <span>Company</span>
        <div className="brain-scene__ring" data-ring="group">
          <span>Finance team</span>
          <p>“Month-end numbers freeze on the third working day.”</p>
        </div>
      </div>
      <div className="brain-scene__ring" data-ring="you">
        <span>Just you</span>
        <p>Lives in Settings › Memory</p>
      </div>
    </div>
  )
}

interface Step {
  value: Concept
  title: string
  description: string
  tag: string
  scene: ReactNode
  link?: { href: string; label: string }
}

const STEPS: readonly Step[] = [
  {
    value: 'topic',
    title: 'One topic, one business idea',
    description: 'Definition, decisions, learned, data.',
    tag: 'Topic',
    scene: <TopicScene />,
    link: { href: '/knowledge/topics', label: 'Browse topics' },
  },
  {
    value: 'trust',
    title: 'What agents follow first',
    description: 'Decisions first, documents last.',
    tag: 'Order of trust',
    scene: <TrustScene />,
    link: { href: '/knowledge/decisions', label: 'See decisions' },
  },
  {
    value: 'status',
    title: 'Every item has a status',
    description: 'From not reviewed to agreed.',
    tag: 'Status',
    scene: <StatusScene />,
  },
  {
    value: 'review',
    title: 'What needs you',
    description: 'Conflicts, confirmations, questions.',
    tag: 'Needs review',
    scene: <ReviewScene />,
    link: { href: '/knowledge/review', label: 'Open Needs review' },
  },
  {
    value: 'applies',
    title: 'Who it applies to',
    description: 'The company, a group, or just you.',
    tag: 'Applies to',
    scene: <AppliesScene />,
    link: { href: '/knowledge/memory', label: 'Open Learned' },
  },
]

export function KnowledgeHelp({ labelled = false }: { labelled?: boolean }) {
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState<Concept>('topic')
  const narrow = useNarrow()
  const step = STEPS.find((s) => s.value === picked) ?? STEPS[0]!
  const stage = (
    <section aria-label={step.title} className="make-stage brain-stage" data-concept={step.value}>
      <span className="make-stage__tag">{step.tag}</span>
      <div className="make-stage__view">{step.scene}</div>
      {step.link ? (
        <div className="brain-stage__foot">
          <Button asChild variant="secondary" size="small">
            <AppLink href={step.link.href}>
              {step.link.label}
              <ArrowRight aria-hidden size={14} />
            </AppLink>
          </Button>
        </div>
      ) : null}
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
          <Button type="button" variant="invisible" onClick={() => setOpen(false)}>
            Close
          </Button>
        }
      >
        <p className="brain-guide__lead">
          Where your company’s knowledge lives, and how agents use it.
        </p>
        <div className="make-guide">
          <div className="make-guide__side">
            <ChoiceList<Concept>
              label="How Brain works"
              value={picked}
              onChange={setPicked}
              describe="always"
              followHover={!narrow}
              items={STEPS.map((s) => ({
                value: s.value,
                title: s.title,
                description: s.description,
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
