import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { FactStrip, type StripFact } from './FactStrip'
import { LogoOrMonogram } from './LogoOrMonogram'
import { StatusMark } from './StatusMark'
import { SETTLED_TONES, type StatusTone } from './statusWords'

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
  detail?: string | null
  logo?: { src?: string | null; seed?: string }
  status?: StatusTone
  reason?: string
  pipeline: StripFact[]
  next?: SourceCardNextStep
}

export function SourceCard({
  name,
  href,
  kind,
  detail,
  logo,
  status,
  reason,
  pipeline,
  next,
}: SourceCardProps) {
  return (
    <div className="source-card">
      <div className="source-card__head">
        <LogoOrMonogram name={name} src={logo?.src} seed={logo?.seed} size={32} />
        <div className="source-card__title">
          <a className="source-card__name" href={href} data-card-title="">
            {name}
          </a>
          <span className="source-card__kind">{detail ? `${kind} · ${detail}` : kind}</span>
        </div>
        {status && !SETTLED_TONES.has(status) && (
          <span className="source-card__status">
            <StatusMark tone={status} />
            {reason && <span className="source-card__reason">{reason}</span>}
          </span>
        )}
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
    </div>
  )
}
