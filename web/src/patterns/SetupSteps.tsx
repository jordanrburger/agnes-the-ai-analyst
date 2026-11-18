import { CheckIcon, CopyIcon, MessageCircleIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { copyText } from './useCopy'
import './SetupSteps.css'

export type SetupStepStatus = 'todo' | 'active' | 'done'

export interface SetupStep {
  id: string
  title: string
  body: ReactNode
  actions?: ReactNode
  extra?: ReactNode
  status?: SetupStepStatus
}

export interface SetupStepsProps {
  steps: SetupStep[]
  label: string
}

function resolved(steps: SetupStep[]): SetupStepStatus[] {
  const statuses = steps.map((step) => step.status ?? 'todo')
  if (statuses.includes('active')) return statuses
  const first = statuses.findIndex((status) => status !== 'done')
  return statuses.map((status, index) => (index === first ? 'active' : status))
}

export function SetupCard({ children }: { children: ReactNode }) {
  return <div className="setup-card">{children}</div>
}

export function SetupSteps({ steps, label }: SetupStepsProps) {
  const statuses = resolved(steps)
  return (
    <SetupCard>
      <ol className="setup-steps" aria-label={label}>
        {steps.map((step, index) => (
          <li key={step.id} className="setup-steps__step" data-status={statuses[index]}>
            <span className="setup-steps__marker" aria-hidden="true">
              {statuses[index] === 'done' ? <CheckIcon size={14} /> : index + 1}
            </span>
            <div className="setup-steps__content">
              <h3 className="setup-steps__title">
                <span className="tw:sr-only">Step {index + 1}: </span>
                {step.title}
              </h3>
              <div className="setup-steps__body">{step.body}</div>
              {step.actions ? <div className="setup-steps__actions">{step.actions}</div> : null}
              {step.extra ? <div className="setup-steps__extra">{step.extra}</div> : null}
            </div>
          </li>
        ))}
      </ol>
    </SetupCard>
  )
}

export function SetupCopyChip({
  value,
  label,
  mono = false,
}: {
  value: string
  label: string
  mono?: boolean
}) {
  return (
    <button
      type="button"
      className="setup-chip"
      data-mono={mono || undefined}
      aria-label={`Copy ${label}`}
      title={`Copy ${label}`}
      onClick={() => void copyText(value)}
    >
      <span className="setup-chip__text">{value}</span>
      <CopyIcon size={14} aria-hidden />
    </button>
  )
}

export function SetupHint({ children }: { children: ReactNode }) {
  return (
    <p className="setup-hint">
      <CheckIcon size={14} aria-hidden />
      <span>{children}</span>
    </p>
  )
}

export function SetupLayout({
  main,
  aside,
  below,
}: {
  main: ReactNode
  aside?: ReactNode
  below?: ReactNode
}) {
  return (
    <div className="setup-layout" data-aside={aside ? '' : undefined}>
      <div className="setup-layout__main">{main}</div>
      {aside ? <aside className="setup-layout__aside">{aside}</aside> : null}
      {below ? <div className="setup-layout__below">{below}</div> : null}
    </div>
  )
}

export function SetupPreview({
  title,
  caption,
  children,
}: {
  title: string
  caption?: string
  children: ReactNode
}) {
  return (
    <section className="setup-preview" aria-label={title}>
      <h3 className="setup-preview__title">{title}</h3>
      <div className="setup-preview__stage">{children}</div>
      {caption ? <p className="setup-preview__caption">{caption}</p> : null}
    </section>
  )
}

export interface SetupMockRow {
  id: string
  icon: ReactNode
  label: string
  status: string
  highlight?: boolean
}

export function SetupMockRows({ rows }: { rows: SetupMockRow[] }) {
  return (
    <ul className="setup-mock">
      {rows.map((row) => (
        <li key={row.id} className="setup-mock__row" data-highlight={row.highlight || undefined}>
          <span className="setup-mock__icon" aria-hidden="true">
            {row.icon}
          </span>
          <span className="setup-mock__label">{row.label}</span>
          <span className="setup-mock__status">{row.status}</span>
          {row.highlight ? <span className="setup-mock__pill">Connect</span> : null}
        </li>
      ))}
    </ul>
  )
}

export interface SetupMockLine {
  text: string
  tone?: 'prompt' | 'warn' | 'action'
}

export function SetupMockTerminal({ lines }: { lines: SetupMockLine[] }) {
  return (
    <div className="setup-terminal" role="img" aria-label="Terminal example">
      {lines.map((line) => (
        <div key={line.text} className="setup-terminal__line" data-tone={line.tone}>
          {line.text}
        </div>
      ))}
    </div>
  )
}

export function SetupPrompts({ title, prompts }: { title: string; prompts: string[] }) {
  return (
    <section className="setup-prompts" aria-label={title}>
      <h3 className="setup-prompts__title">{title}</h3>
      <ul className="setup-prompts__list">
        {prompts.map((prompt) => (
          <li key={prompt} className="setup-prompts__item">
            <MessageCircleIcon size={16} aria-hidden />
            <span>{prompt}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}
