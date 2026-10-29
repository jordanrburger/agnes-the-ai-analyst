import { Badge, Card } from '@keboola/design'
import type { ReactNode } from 'react'
import { IndexCardLink, KindTile } from '../../patterns'
import { AgnesIcon } from '../../patterns/icons/AgnesIcon'
import { AppLink } from '../../patterns/AppLink'
import { ProseHtml, type ServerSanitizedHtml } from '../../patterns/ProseView'
import { SectionHead } from './parts'

interface Destination {
  href: string
  title: string
  desc: ReactNode
  mark: ReactNode
  isNew?: boolean
}

export function Explore({ brandShort, isAdmin }: { brandShort: string; isAdmin: boolean }) {
  const destinations: Destination[] = [
    {
      href: '/marketplace',
      title: 'Plugin marketplace',
      mark: <KindTile kind="plugins" size={40} />,
      desc: (
        <>
          Two tiers: <strong>Curated</strong> (official, vetted — Asana, Jira, GWS, GitHub) and{' '}
          <strong>Flea Market</strong> (team-shared, lower bar — anyone can publish for the team).
        </>
      ),
    },
    {
      href: '/catalog',
      title: 'Data packages',
      mark: <KindTile kind="data" size={40} />,
      desc: 'Tables, schema, metric definitions registered by your team. Subscribe + query.',
    },
    {
      href: '/marketplace?type=skills',
      title: 'Skills',
      mark: <KindTile kind="skill" size={40} />,
      isNew: true,
      desc: (
        <>
          Two tiers: <strong>Curated</strong> (official workflow templates — brainstorming,
          planning, review) and <strong>Flea Market</strong> (team-shared skills you and your
          colleagues publish).
        </>
      ),
    },
    {
      href: '/corporate-memory',
      title: 'Memory',
      mark: <KindTile kind="memory" size={40} />,
      desc: 'Shared analyst knowledge and prior solutions. Searchable, versioned.',
    },
  ]
  if (isAdmin) {
    destinations.push({
      href: '/activity-center',
      title: 'Activity center',
      mark: (
        <KindTile kind="group" size={40}>
          <AgnesIcon name="activity" size={20} />
        </KindTile>
      ),
      desc: 'Adoption analytics across your team. Sessions, plugins, prompt patterns.',
    })
  }

  return (
    <section id="look-around" className="tw:flex tw:flex-col tw:gap-6">
      <SectionHead
        eyebrow={`${brandShort} workspace`}
        title="Explore your workspace"
        lede={`Jump into any part of ${brandShort} — what your team has registered, what's curated company-wide, and what's shared by your colleagues.`}
      />
      <div className="tw:grid tw:gap-4 tw:sm:grid-cols-2 tw:lg:grid-cols-3">
        {destinations.map((destination) => (
          <Card bordered padding="small" key={destination.href}>
            <IndexCardLink
              href={destination.href}
              title={
                <span className="tw:flex tw:items-center tw:justify-between tw:gap-3">
                  <span className="tw:flex tw:items-center tw:gap-2">
                    {destination.title} →
                    {destination.isNew ? (
                      <Badge variant="pill" color="gray-inverse">
                        New
                      </Badge>
                    ) : null}
                  </span>
                  {destination.mark}
                </span>
              }
              description={destination.desc}
            />
          </Card>
        ))}
      </div>
    </section>
  )
}

export function WhatsNew({ html }: { html: string }) {
  return (
    <section className="tw:flex tw:flex-col tw:gap-3">
      <div className="tw:flex tw:items-baseline tw:justify-between tw:gap-3">
        <h2 className="tw:m-0 tw:text-2xl tw:font-semibold">What's new</h2>
        <AppLink href="/news">Read more →</AppLink>
      </div>
      <ProseHtml html={html as ServerSanitizedHtml} />
    </section>
  )
}
