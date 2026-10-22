import type { MouseEvent } from 'react'
import { AppLink } from './AppLink'
import './LandingPage.css'

export interface LineFact {
  id: string
  text: string
  href?: string
}

export function jumpToSection(event: MouseEvent<HTMLAnchorElement>, href: string) {
  const target = document.getElementById(href.slice(1))
  if (!target) return
  event.preventDefault()
  const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  target.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' })
  const heading = target.querySelector<HTMLElement>('h1, h2, h3, h4') ?? target
  if (!heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1')
  heading.focus({ preventScroll: true })
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

export function FactLine({ facts, label }: { facts: LineFact[]; label?: string }) {
  if (facts.length === 0) return null
  return (
    <p className="fact-line">
      {label && <span className="tw:sr-only">{label}: </span>}
      {facts.map((fact, index) => {
        const text = index === 0 ? capital(fact.text) : fact.text
        const joint = index === 0 ? '' : index === facts.length - 1 ? ' and ' : ', '
        return (
          <span key={fact.id}>
            {joint}
            {fact.href?.startsWith('#') ? (
              <a
                href={fact.href}
                className="fact-line__fact"
                onClick={(event) => jumpToSection(event, fact.href!)}
              >
                {text}
              </a>
            ) : fact.href ? (
              <AppLink href={fact.href} className="fact-line__fact">
                {text}
              </AppLink>
            ) : (
              text
            )}
          </span>
        )
      })}
      .
    </p>
  )
}
