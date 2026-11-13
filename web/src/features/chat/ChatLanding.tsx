import { Button } from '@keboola/design'
import { ArrowUpRight, Link2, Moon, Sun } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AppLink } from '../../patterns/AppLink'
import { LogoOrMonogram } from '../../patterns/LogoOrMonogram'
import { RecordTitle } from '../../patterns/RecordTitle'
import { ResourceChip } from '../../patterns/ResourceChip'
import { ReachLineView } from './ReachLineView'
import type { LandingView } from './useLanding'

export const ChatLanding = ({
  view,
  brand,
  branded,
  brandMark,
  agentId,
  picker,
  composer,
  starters,
  bare = false,
}: {
  view: LandingView
  brand: string
  branded: boolean
  brandMark: string | null
  agentId: string | null
  picker: ReactNode
  composer: ReactNode
  starters: ReactNode
  bare?: boolean
}) => {
  const TimeIcon = view.greeting.night ? Moon : Sun
  return (
    <section
      aria-label="Start a conversation"
      className={
        bare
          ? 'chat-gutter tw:mx-auto tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3 tw:px-4 tw:py-8 tw:text-center'
          : 'chat-gutter tw:mx-auto tw:grid tw:w-full tw:flex-1 tw:gap-3 tw:px-4 tw:py-8 tw:text-center'
      }
      style={
        bare
          ? { maxWidth: 784, marginBlock: 'auto' }
          : { maxWidth: 784, gridTemplateRows: '1fr auto 1fr' }
      }
    >
      {!bare && (
        <div className="tw:flex tw:flex-col tw:items-center tw:gap-3 tw:self-end">
          <p className="tw:m-0 tw:flex tw:items-center tw:gap-1.5 tw:text-sm tw:text-muted-foreground">
            <TimeIcon aria-hidden size={15} />
            {view.greeting.text}
          </p>
          {branded && !agentId ? (
            <LogoOrMonogram name={brand} src={brandMark} seed={brand} size={88} />
          ) : (
            <AgentAvatar
              seed={agentId ?? 'default'}
              size={88}
              kind={agentId ? 'named' : 'default'}
              track
            />
          )}
          {!view.setup && (
            <>
              {picker}
              <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">
                {view.description}
              </p>
              <ReachLineView line={view.reach} />
            </>
          )}
          {!view.setup && view.skills.names.length > 0 && (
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
              <RecordTitle className="chat-landing__title tw:m-0 tw:text-3xl tw:font-semibold">
                {view.setup.heading}
              </RecordTitle>
              <p className="tw:m-0 tw:max-w-prose tw:text-base tw:text-muted-foreground">
                {view.setup.lede}
              </p>
              <Button asChild>
                <AppLink href={view.setup.action.href}>{view.setup.action.label}</AppLink>
              </Button>
            </>
          )}
          {view.trust && <p className="tw:m-0 tw:max-w-prose tw:text-sm">{view.trust}</p>}
          {view.lede && <p className="tw:m-0 tw:max-w-prose tw:text-sm">{view.lede}</p>}
          {view.composerNote && (
            <div className="tw:flex tw:justify-center tw:pb-2">
              <ReachLineView line={view.composerNote} />
            </div>
          )}
        </div>
      )}
      <div className="tw:w-full tw:pt-3 tw:text-left">{composer}</div>
      <div className="tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3 tw:self-start">
        {starters}
        {!bare && view.offerTools && (
          <AppLink
            href="/home#connect"
            className="tw:inline-flex tw:items-center tw:gap-1.5 tw:text-sm tw:text-primary"
          >
            <Link2 aria-hidden size={14} />
            Use this same knowledge in Claude Code, Cursor or your terminal
            <ArrowUpRight aria-hidden size={13} />
          </AppLink>
        )}
      </div>
    </section>
  )
}
