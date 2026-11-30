import { Card, DashboardHero } from '@keboola/design'
import { KindTile, Note } from '../../patterns'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import { ProseHtml, type ServerSanitizedHtml } from '../../patterns/ProseView'
import { ScrollToButton } from './parts'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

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

const PILLARS: { kind: KindGlyphName; title: string; desc: string }[] = [
  {
    kind: 'data',
    title: 'Data packages',
    desc: 'Tables, schema, metric definitions your team has registered — documented business rules.',
  },
  {
    kind: 'plugins',
    title: 'Plugins',
    desc: 'Asana, Jira, Google Workspace, Atlassian, GitHub. Curated & community-built.',
  },
  {
    kind: 'skill',
    title: 'Skills',
    desc: 'Reusable workflow templates Claude follows — brainstorming, planning, review, debugging. Curated company-wide, plus community ones your colleagues publish and share.',
  },
  {
    kind: 'memory',
    title: 'Memory',
    desc: "Shared analyst knowledge and prior solutions, fed back into Claude's context on demand.",
  },
]

export function Hero({ name, brand, brandShort, onboarded, overviewHtml, support }: HeroProps) {
  return (
    <div id="home-intro" className="tw:flex tw:flex-col tw:gap-6">
      <DashboardHero>
        <DashboardHero.Body>
          <DashboardHero.Eyebrow>Welcome, {name}</DashboardHero.Eyebrow>
          <DashboardHero.Title>
            {brand} is your team's <span className="tw:text-primary">AI workspace.</span>
            {brandShort !== brand ? ` Call me ${brandShort}.` : null}
          </DashboardHero.Title>
          <DashboardHero.Description>
            One place to reach {brandShort}'s curated data, plugins, skills, and shared memory — so
            your AI agent stops guessing and starts answering. Curated, versioned, kept current. The
            system learns from every session and extends coverage so the next question doesn't trip
            on the same gap.
          </DashboardHero.Description>
          <DashboardHero.Description>
            Think of it as your <em>AI Chief of Staff</em> — it lives in a folder on your computer,
            gives you access to company data and curated skills, and lets you share your own skills
            and plugins back to the team. You run all your projects inside and it learns from it.
          </DashboardHero.Description>
          <DashboardHero.Actions>
            {onboarded ? null : (
              <ScrollToButton target="agent-setup" variant="primary">
                Set up in ~15 min →
              </ScrollToButton>
            )}
            <ScrollToButton target="look-around" variant="secondary">
              Just browse — no install needed
            </ScrollToButton>
          </DashboardHero.Actions>
        </DashboardHero.Body>
      </DashboardHero>
      <div className="tw:grid tw:grid-cols-1 tw:gap-4 tw:sm:grid-cols-2 tw:lg:grid-cols-4">
        {PILLARS.map((pillar) => (
          <Card
            key={pillar.title}
            bordered
            padding="medium"
            className="tw:flex tw:flex-col tw:gap-3"
          >
            <KindTile kind={pillar.kind} size={40} />
            <div className="tw:text-base tw:font-semibold tw:text-foreground">{pillar.title}</div>
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{pillar.desc}</p>
          </Card>
        ))}
      </div>
      {overviewHtml ? <ProseHtml html={overviewHtml as ServerSanitizedHtml} /> : null}
      {support.length ? (
        <Note tone="neutral" heading="Support">
          {support.map((part, index) =>
            part.href ? (
              <AppLink
                key={index}
                href={part.href}
                external={!part.href.startsWith('mailto:')}
                className={TEXT_LINK}
              >
                {part.text}
              </AppLink>
            ) : (
              <span key={index}>{part.text}</span>
            ),
          )}
        </Note>
      ) : null}
    </div>
  )
}
