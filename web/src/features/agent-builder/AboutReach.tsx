import { Note, StateView } from '../../patterns'
import type { AgentReach } from '../agents-list/api'
import { Ledger, LedgerRow } from '../agents-list/agentParts'
import {
  REACH_FAILED,
  REACH_LOADING,
  ownerFirstName,
  reachView,
  type AboutInfo,
} from './aboutModel'

export interface AboutReachProps {
  reach: { data?: AgentReach; isError: boolean }
  info: AboutInfo
}

const muted = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export function AboutReach({ reach, info }: AboutReachProps) {
  if (reach.isError || reach.data?.unavailable) return <p className={muted}>{REACH_FAILED}</p>
  if (!reach.data) return <StateView state="loading" message={REACH_LOADING} />
  const view = reachView(reach.data, info)
  const owner = ownerFirstName(info)
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {view.openNote && (
        <Note tone="neutral" role="status">
          {view.openNote}
        </Note>
      )}
      {view.empty ? (
        <p className={muted}>{view.empty}</p>
      ) : (
        <Ledger>
          {view.rows.map((row) => (
            <LedgerRow key={row.area} label={row.label} text>
              {row.unresolved ? (
                <span className={muted}>Couldn’t be checked right now.</span>
              ) : (
                <span className="tw:flex tw:flex-col tw:gap-1">
                  {row.heading && <span className={muted}>{row.heading}</span>}
                  {row.openEnded ? (
                    <>
                      <strong>Everything you and {owner} can both reach</strong>
                      {row.items.length > 0 && (
                        <span className={muted}>Includes {row.items.join(' · ')}</span>
                      )}
                      {row.hidden && <span className={muted}>{row.hidden}</span>}
                    </>
                  ) : (
                    <span>
                      {row.items.join(' · ')}
                      {row.hidden && (
                        <span className="tw:text-muted-foreground">
                          {row.items.length > 0 ? ' · ' : ''}
                          {row.hidden}
                        </span>
                      )}
                    </span>
                  )}
                  {row.actsAs.map((actor) => (
                    <span
                      key={actor.sentence}
                      className={actor.broken ? 'tw:text-sm tw:text-destructive' : muted}
                    >
                      {actor.sentence}
                    </span>
                  ))}
                </span>
              )}
            </LedgerRow>
          ))}
        </Ledger>
      )}
      {view.callouts.length > 0 && (
        <Note
          items={view.callouts.map((callout) => ({
            id: callout.kind,
            tone: 'neutral',
            title: callout.title,
            detail: callout.body,
          }))}
        />
      )}
    </div>
  )
}
