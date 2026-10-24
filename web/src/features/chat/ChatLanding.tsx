import { Button } from '@keboola/design'
import { ArrowUpRight, Link2, Moon, Sun } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import { LogoOrMonogram } from '../../patterns/LogoOrMonogram'
import { ResourceChip } from '../../patterns/ResourceChip'
import { ReachLineView } from './ReachLineView'
import type { LandingView } from './useLanding'

export const ChatLanding = ({
  view,
  brand,
  branded,
  agentId,
  picker,
  starters,
}: {
  view: LandingView
  brand: string
  branded: boolean
  agentId: string | null
  picker: ReactNode
  starters: ReactNode
}) => {
  const TimeIcon = view.greeting.night ? Moon : Sun
  return (
    <section
      aria-label="Start a conversation"
      className="tw:mx-auto tw:flex tw:w-full tw:max-w-2xl tw:flex-col tw:items-center tw:gap-3 tw:px-4 tw:py-8 tw:text-center"
    >
      <p className="tw:m-0 tw:flex tw:items-center tw:gap-1.5 tw:text-sm tw:text-muted-foreground">
        <TimeIcon aria-hidden size={15} />
        {view.greeting.text}
      </p>
      {branded && !agentId ? (
        <LogoOrMonogram name={brand} seed={brand} size={64} />
      ) : (
        <AgentAvatar
          seed={agentId ?? 'default'}
          size={64}
          kind={agentId ? 'named' : 'default'}
          track
        />
      )}
      {picker}
      <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">
        {view.description}
      </p>
      <ReachLineView line={view.reach} />
      {view.skills.names.length > 0 && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-1.5 tw:text-sm tw:text-muted-foreground">
          <span>Skills</span>
          {view.skills.names.map((name) => (
            <ResourceChip key={name} kind="skill" name={name} size="sm" />
          ))}
          {view.skills.more > 0 && <span>+{view.skills.more}</span>}
        </div>
      )}
      {view.setup && (
        <>
          <h2 className="tw:m-0 tw:text-xl tw:font-semibold">{view.setup.heading}</h2>
          <p className="tw:m-0 tw:max-w-prose tw:text-sm">{view.setup.lede}</p>
          <Button asChild>
            <AppLink href={view.setup.action.href}>{view.setup.action.label}</AppLink>
          </Button>
        </>
      )}
      {view.trust && <p className="tw:m-0 tw:max-w-prose tw:text-sm">{view.trust}</p>}
      {view.lede && <p className="tw:m-0 tw:max-w-prose tw:text-sm">{view.lede}</p>}
      {starters}
      {view.offerTools && (
        <AppLink
          href="/how-it-works#connect"
          className="tw:inline-flex tw:items-center tw:gap-1.5 tw:text-sm tw:text-primary"
        >
          <Link2 aria-hidden size={14} />
          Use this same knowledge in Claude Code, Cursor or your terminal
          <ArrowUpRight aria-hidden size={13} />
        </AppLink>
      )}
    </section>
  )
}
