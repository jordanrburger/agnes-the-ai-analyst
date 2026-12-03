import { Button, Textarea, Label } from '@keboola/design'
import { useId, useState, type FormEvent } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { LeaveGuard } from '../../patterns/leaveGuard'

const TEAM = ['analyst', 'watcher', 'digest', 'brief']

const TRAITS = [
  { title: 'Works on its own', text: 'Runs on a schedule and tells you when it needs you.' },
  { title: 'Knows its job', text: 'Uses only the data, files and connections you give it.' },
  {
    title: 'Works for the team',
    text: 'Share it with a group once an admin approves what it can use.',
  },
]

export interface AgentsWelcomeProps {
  brand: string
  variant?: 'page' | 'pane'
  start: WelcomeStart
}

export interface WelcomeStart {
  describe?: (brief: string) => void
  blank: () => void
  busy: boolean
}

export function AgentsWelcome({ brand, variant = 'page', start }: AgentsWelcomeProps) {
  const [brief, setBrief] = useState('')
  const titleId = useId()
  const briefId = useId()
  const hintId = useId()
  const page = variant === 'page'
  const Title = variant === 'page' ? 'h1' : 'h2'

  const [handedOff, setHandedOff] = useState(false)

  const draft = (e: FormEvent) => {
    e.preventDefault()
    if (!brief.trim() || !start.describe) return
    setHandedOff(true)
    start.describe(brief.trim())
  }

  return (
    <section className={`agents-welcome agents-welcome--${variant}`} aria-labelledby={titleId}>
      <div className="agents-welcome__hero">
        <div className="agents-welcome__team" aria-hidden>
          {TEAM.map((seed) => (
            <span key={seed} className="agents-welcome__face">
              <AgentAvatar seed={seed} size={variant === 'page' ? 36 : 28} />
            </span>
          ))}
        </div>
        <Title id={titleId} className="agents-welcome__title">
          {variant === 'page' ? 'Build your team of AI colleagues' : 'Build your first agent'}
        </Title>
        <p className="agents-welcome__lede">
          {brand} answers when you ask. An agent takes a job off your hands: you set it up once and
          it keeps doing the work.
        </p>
      </div>

      <ul className="agents-welcome__traits">
        {TRAITS.map((t) => (
          <li key={t.title} className="agents-welcome__trait">
            <strong>{t.title}</strong>
            <span>{t.text}</span>
          </li>
        ))}
      </ul>

      {start.describe ? (
        <form className="agents-welcome__ask" onSubmit={draft}>
          <LeaveGuard dirty={brief.trim() !== '' && !handedOff} />
          <Label htmlFor={briefId} className="agents-welcome__label">
            Describe a job
          </Label>
          <Textarea
            id={briefId}
            aria-describedby={hintId}
            minRows={2}
            maxRows={6}
            value={brief}
            maxLength={2000}
            placeholder="What should it do?"
            onValueChange={setBrief}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                e.currentTarget.form?.requestSubmit()
              }
            }}
          />
          <div className="agents-welcome__ask-foot">
            <p id={hintId} className="agents-welcome__hint">
              For example, “Every Monday, summarise last week’s pipeline changes for the sales
              leads.” Your new agent asks what else it needs and names itself after the job.
            </p>
            <Button
              type="submit"
              variant="primary"
              disabledReason={
                start.busy
                  ? 'Creating the agent…'
                  : brief.trim()
                    ? undefined
                    : 'Describe the job first.'
              }
            >
              Create agent
            </Button>
          </div>
        </form>
      ) : null}

      <div className="agents-welcome__starters">
        <div className="agents-welcome__foot">
          <Button
            variant="secondary"
            size="small"
            onClick={start.blank}
            disabledReason={start.busy ? 'Creating the agent…' : undefined}
          >
            Start blank
          </Button>
          <span>
            {start.describe
              ? page
                ? 'It asks what its job is. Agents your team shares with you appear here too.'
                : 'It asks what its job is.'
              : page
                ? 'Set it up yourself. Agents your team shares with you appear here too.'
                : 'Set it up yourself.'}
          </span>
        </div>
      </div>
    </section>
  )
}
