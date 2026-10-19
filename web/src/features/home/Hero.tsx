import { Card, Link } from '@keboola/design'
import { Note } from '../../patterns'
import { ProseHtml, type ServerSanitizedHtml } from '../../patterns/ProseView'
import { Eyebrow, ScrollToButton } from './parts'

export interface SupportPart {
  text: string | null
  href: string | null
}

export interface HeroProps {
  name: string
  brand: string
  brandShort: string
  onboarded: boolean
  overviewHtml: string
  support: SupportPart[]
}

const PILLARS = [
  {
    title: 'Data packages',
    desc: 'Tables, schema, metric definitions your team has registered — documented business rules.',
  },
  {
    title: 'Plugins',
    desc: 'Asana, Jira, Google Workspace, Atlassian, GitHub. Curated & community-built.',
  },
  {
    title: 'Skills',
    desc: 'Reusable workflow templates Claude follows — brainstorming, planning, review, debugging. Curated company-wide, plus community ones your colleagues publish and share.',
  },
  {
    title: 'Memory',
    desc: "Shared analyst knowledge and prior solutions, fed back into Claude's context on demand.",
  },
]

export function Hero({ name, brand, brandShort, onboarded, overviewHtml, support }: HeroProps) {
  return (
    <Card bordered padding="large" className="tw:flex tw:flex-col tw:gap-6">
      <Eyebrow>Welcome, {name}</Eyebrow>
      <h1 className="tw:m-0 tw:text-4xl tw:leading-tight tw:font-bold tw:text-foreground">
        {brand} is your team's <span className="tw:text-primary">AI workspace.</span>
        {brandShort !== brand ? ` Call me ${brandShort}.` : null}
      </h1>
      <div className="tw:flex tw:max-w-prose tw:flex-col tw:gap-3 tw:text-base tw:text-muted-foreground">
        <p className="tw:m-0">
          One place to reach {brandShort}'s curated data, plugins, skills, and shared memory — so
          your AI agent stops guessing and starts answering. Curated, versioned, kept current. The
          system learns from every session and extends coverage so the next question doesn't trip on
          the same gap.
        </p>
        <p className="tw:m-0">
          Think of it as your <em>AI Chief of Staff</em> — it lives in a folder on your computer,
          gives you access to company data and curated skills, and lets you share your own skills
          and plugins back to the team. You run all your projects inside and it learns from it.
        </p>
      </div>
      <div className="tw:flex tw:flex-wrap tw:gap-3">
        {onboarded ? null : (
          <ScrollToButton target="agent-setup" variant="primary">
            Set up in ~15 min →
          </ScrollToButton>
        )}
        <ScrollToButton target="look-around" variant="secondary">
          Just browse — no install needed
        </ScrollToButton>
      </div>
      <div className="tw:grid tw:grid-cols-1 tw:gap-6 tw:border-t tw:border-border tw:pt-4 tw:sm:grid-cols-2 tw:lg:grid-cols-4">
        {PILLARS.map((pillar) => (
          <div key={pillar.title} className="tw:flex tw:flex-col tw:gap-1">
            <div className="tw:text-sm tw:font-semibold tw:text-foreground">{pillar.title}</div>
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{pillar.desc}</p>
          </div>
        ))}
      </div>
      {overviewHtml ? <ProseHtml html={overviewHtml as ServerSanitizedHtml} /> : null}
      {support.length ? (
        <Note tone="neutral" heading="Support">
          {support.map((part, index) =>
            part.href ? (
              <Link key={index} href={part.href}>
                {part.text}
              </Link>
            ) : (
              <span key={index}>{part.text}</span>
            ),
          )}
        </Note>
      ) : null}
    </Card>
  )
}
