import { ArrowUpRight, Link2 } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import { LandingPage } from '../../patterns/LandingPage'
import { Note } from '../../patterns/Note'
import { PageTitledContext, useListTitleTag } from '../../patterns/PaneHost'
import { ResourceChip } from '../../patterns/ResourceChip'
import { ReachLineView } from './ReachLineView'
import type { LandingView } from './useLanding'

const START_COLUMN = { maxWidth: 760 }
const COMPOSER_BLEED = { marginInline: -16, marginBottom: -16 }
const LEAD =
  'tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-2 tw:text-center tw:text-sm tw:text-muted-foreground'

export const ChatLanding = ({
  view,
  agentId,
  picker,
  composer,
  starters,
  recent,
  described = false,
  bare = false,
}: {
  view: LandingView
  agentId: string | null
  picker: ReactNode
  composer: ReactNode
  starters: ReactNode
  recent?: ReactNode
  described?: boolean
  bare?: boolean
}) => {
  const titleTag = useListTitleTag()
  if (bare)
    return (
      <section
        aria-label="Start a conversation"
        className="chat-gutter tw:mx-auto tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3 tw:px-4 tw:py-8 tw:text-center"
        style={{ maxWidth: 784, marginBlock: 'auto' }}
      >
        <div className="tw:w-full tw:pt-3 tw:text-left">{composer}</div>
        <div className="tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3">{starters}</div>
      </section>
    )
  const introduced = agentId || picker || described || view.skills.names.length > 0 || view.trust
  const lead = introduced ? (
    <PageTitledContext.Provider value>
      <div className={LEAD}>
        {agentId && <AgentAvatar seed={agentId} size={40} kind="named" track />}
        {picker}
        {(agentId || described) && <p className="tw:m-0 tw:max-w-prose">{view.description}</p>}
        {agentId && view.reach.kind !== 'none' && <ReachLineView line={view.reach} />}
        {view.skills.names.length > 0 && (
          <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-1.5">
            <span>Skills</span>
            {view.skills.names.map((name) => (
              <ResourceChip key={name} kind="skill" name={name} size="sm" />
            ))}
            {view.skills.more > 0 && <span>+{view.skills.more}</span>}
          </div>
        )}
        {view.trust && <p className="tw:m-0 tw:max-w-prose">{view.trust}</p>}
      </div>
    </PageTitledContext.Provider>
  ) : undefined
  return (
    <div className="chat-gutter tw:w-full tw:overflow-x-clip tw:px-4 tw:pt-4">
      <LandingPage
        title={view.greeting.text}
        titleTag={titleTag}
        lead={lead}
        hero={
          <div className="ask-bar tw:mx-auto tw:w-full" style={START_COLUMN}>
            <div className="tw:text-left" style={COMPOSER_BLEED}>
              {composer}
            </div>
            {view.setup && (
              <Note
                tone="neutral"
                heading={view.setup.heading}
                actions={[{ label: view.setup.action.label, href: view.setup.action.href }]}
              >
                {view.setup.lede}
              </Note>
            )}
            {view.composerNote && (
              <div className="tw:flex tw:justify-center">
                <ReachLineView line={view.composerNote} />
              </div>
            )}
            {view.lede && <p className={`${LEAD} tw:m-0`}>{view.lede}</p>}
            {starters}
            {view.offerTools && (
              <AppLink
                href="/home#connect"
                className="tw:inline-flex tw:items-center tw:justify-center tw:gap-1.5 tw:text-sm tw:text-primary"
              >
                <Link2 aria-hidden size={14} />
                Use this same knowledge in Claude Code, Cursor or your terminal
                <ArrowUpRight aria-hidden size={13} />
              </AppLink>
            )}
          </div>
        }
      >
        {recent ? (
          <div className="tw:mx-auto tw:w-full" style={START_COLUMN}>
            {recent}
          </div>
        ) : null}
      </LandingPage>
    </div>
  )
}
