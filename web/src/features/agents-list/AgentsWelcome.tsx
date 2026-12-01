import { AppLink } from '../../patterns'
import { Button, ButtonInline, Textarea, Label } from '@keboola/design'
import { useEffect, useId, useState, type FormEvent } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { LeaveGuard } from '../../patterns/leaveGuard'
import type { AgentTemplate } from './api'
import { writeBuilderBrief } from './builderBrief'
import { builderRetired } from './model'

const TEAM = ['analyst', 'watcher', 'digest', 'brief']

const TRAITS = [
  { title: 'Works on its own', text: 'Runs on a schedule and tells you when it needs you.' },
  { title: 'Knows its job', text: 'Uses only the data, files and connections you give it.' },
  {
    title: 'Works for the team',
    text: 'Share it with a group once an admin approves what it can use.',
  },
]

export const STARTERS_SHOWN = 3
export const PAGE_STARTERS_SHOWN = 6
export const blankAgentHref = () => (builderRetired() ? '/agents' : '/agents/build?new=1')

export interface WelcomeTemplateGroup {
  key: string
  title: string
  templates: AgentTemplate[]
}

export interface AgentsWelcomeProps {
  brand: string
  templates: AgentTemplate[]
  groups?: WelcomeTemplateGroup[]
  variant?: 'page' | 'pane'
  templateHref: (template: AgentTemplate) => string
  onAllTemplates: () => void
  start?: WelcomeStart
}

export interface WelcomeStart {
  describe: (brief: string) => void
  blank: () => void
  useTemplate: (template: AgentTemplate) => void
  busy: boolean
}

export function AgentsWelcome({
  brand,
  templates,
  groups,
  variant = 'page',
  templateHref,
  onAllTemplates,
  start,
}: AgentsWelcomeProps) {
  const [brief, setBrief] = useState('')
  const titleId = useId()
  const briefId = useId()
  const hintId = useId()
  const page = variant === 'page'
  const limit = page ? PAGE_STARTERS_SHOWN : STARTERS_SHOWN
  const starters = templates.slice(0, limit)
  const shownGroups = limitGroups(
    page && groups ? groups : [{ key: 'starters', title: '', templates: starters }],
    limit,
  )
  const more = templates.length > limit
  const titled = shownGroups.length > 1
  const Title = variant === 'page' ? 'h1' : 'h2'

  const [handedOff, setHandedOff] = useState(false)
  useEffect(() => {
    if (handedOff && !start) window.location.assign(blankAgentHref())
  }, [handedOff, start])

  const draft = (e: FormEvent) => {
    e.preventDefault()
    if (!brief.trim()) return
    if (start) {
      setHandedOff(true)
      start.describe(brief.trim())
      return
    }
    writeBuilderBrief(brief)
    setHandedOff(true)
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
            For example, “Every Monday, summarise last week’s pipeline changes for the sales leads.”{' '}
            {start
              ? 'Your new agent asks what else it needs and names itself after the job.'
              : `${brand} drafts the instructions and settings for you to review.`}
          </p>
          <Button
            type="submit"
            variant="primary"
            disabledReason={
              start?.busy
                ? 'Creating the agent…'
                : brief.trim()
                  ? undefined
                  : 'Describe the job first.'
            }
          >
            {start ? 'Create agent' : 'Build it'}
          </Button>
        </div>
      </form>

      <div className="agents-welcome__starters">
        {starters.length > 0 ? (
          <>
            <div className="agents-welcome__starters-head">
              <span className="agents-welcome__label">Or start from a template</span>
              {more ? (
                <ButtonInline type="button" onClick={onAllTemplates}>
                  Browse all templates ({templates.length})
                </ButtonInline>
              ) : null}
            </div>
            {shownGroups.map((g) => (
              <section
                key={g.key}
                className="agents-welcome__group"
                aria-label={g.title || undefined}
              >
                {titled ? <h2 className="agents-welcome__group-title">{g.title}</h2> : null}
                <ul className="agents-welcome__grid">
                  {g.templates.map((t) => (
                    <li key={t.id}>
                      <AppLink
                        className="agents-welcome__starter"
                        href={templateHref(t)}
                        aria-disabled={start?.busy || undefined}
                        onClick={
                          start
                            ? (e) => {
                                e.preventDefault()
                                if (!start.busy) start.useTemplate(t)
                              }
                            : undefined
                        }
                      >
                        <strong>{t.name}</strong>
                        {t.description ? <span>{t.description}</span> : null}
                        <em>Use template</em>
                      </AppLink>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </>
        ) : null}
        <div className="agents-welcome__foot">
          {start ? (
            <Button
              variant="secondary"
              size="small"
              onClick={start.blank}
              disabledReason={start.busy ? 'Creating the agent…' : undefined}
            >
              Start blank
            </Button>
          ) : (
            <Button variant="secondary" size="small" asChild>
              <AppLink href={blankAgentHref()}>Start blank</AppLink>
            </Button>
          )}
          <span>
            {start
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

function limitGroups(groups: WelcomeTemplateGroup[], limit: number): WelcomeTemplateGroup[] {
  let left = limit
  const out: WelcomeTemplateGroup[] = []
  for (const g of groups) {
    if (left <= 0) break
    const templates = g.templates.slice(0, left)
    left -= templates.length
    if (templates.length > 0) out.push({ ...g, templates })
  }
  return out
}
