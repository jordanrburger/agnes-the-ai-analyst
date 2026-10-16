import { Button } from '@keboola/design'
import { useId, type ReactNode } from 'react'
import { FactStrip, type StripFact } from './FactStrip'
import { LogoOrMonogram } from './LogoOrMonogram'
import { StatusMark } from './StatusMark'
import type { StatusTone } from './statusWords'

export interface SourceCardStatus {
  tone: StatusTone
  label?: string
}

export interface SourceCardNextStep {
  text: ReactNode
  cta: string
  href: string
  verify?: { label: string; href: string }
}

export interface SourceCardProps {
  name: string
  href: string
  kind: string
  logo?: { src?: string | null; seed?: string }
  status?: SourceCardStatus
  pipeline: StripFact[]
  next?: SourceCardNextStep
}

export function SourceCard({ name, href, kind, logo, status, pipeline, next }: SourceCardProps) {
  const id = useId()
  return (
    <article className="source-card" aria-labelledby={`${id}-name`}>
      <div className="source-card__head">
        <LogoOrMonogram name={name} src={logo?.src} seed={logo?.seed} size={32} />
        <div className="source-card__title">
          <a className="source-card__name" href={href} id={`${id}-name`} data-card-title="">
            {name}
          </a>
          <span className="source-card__kind">{kind}</span>
        </div>
        {status && <StatusMark tone={status.tone} label={status.label} quiet />}
      </div>
      <FactStrip facts={pipeline} label={`${name} pipeline`} />
      {next && (
        <div className="source-card__next">
          <span className="source-card__next-text">{next.text}</span>
          <span className="source-card__next-actions">
            <Button asChild variant="primary" size="small">
              <a href={next.href}>{next.cta}</a>
            </Button>
            {next.verify && (
              <a className="source-card__verify" href={next.verify.href}>
                {next.verify.label}
              </a>
            )}
          </span>
        </div>
      )}
    </article>
  )
}
