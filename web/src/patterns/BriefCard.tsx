import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { AppLink } from './AppLink'
import { jumpToSection } from './FactLine'
import { KindGlyph, type KindGlyphName } from './KindGlyph'
import './LandingPage.css'

export interface BriefItem {
  id: string
  text: string
  href: string
  kind: KindGlyphName
  tone?: 'good' | 'bad' | 'neutral'
}

export interface BriefCardProps {
  title: string
  meta?: ReactNode
  items: BriefItem[]
  onDismiss?: () => void
  dismissLabel?: string
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

export function BriefCard({
  title,
  meta,
  items,
  onDismiss,
  dismissLabel = 'Got it',
}: BriefCardProps) {
  if (items.length === 0) return null
  return (
    <section className="brief-card" aria-label={title}>
      <header className="brief-card__head">
        <h2 className="brief-card__title">{title}</h2>
        {meta && <span className="brief-card__meta">{meta}</span>}
        {onDismiss && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            className="brief-card__dismiss"
            onClick={onDismiss}
          >
            {dismissLabel}
          </Button>
        )}
      </header>
      <ul className="brief-card__list">
        {items.map((item) => {
          const body = (
            <>
              <span className="brief-card__glyph" data-tone={item.tone ?? 'neutral'}>
                <KindGlyph kind={item.kind} size={16} />
              </span>
              <span className="brief-card__text">{capital(item.text)}</span>
            </>
          )
          return (
            <li key={item.id}>
              {item.href.startsWith('#') ? (
                <a
                  href={item.href}
                  className="brief-card__line"
                  onClick={(event) => jumpToSection(event, item.href)}
                >
                  {body}
                </a>
              ) : (
                <AppLink href={item.href} className="brief-card__line">
                  {body}
                </AppLink>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}
