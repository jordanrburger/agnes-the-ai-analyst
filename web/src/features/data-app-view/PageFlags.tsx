import { Button } from '@keboola/design'
import { Flag } from '@keboola/design/icons'
import { pluralize } from '../../patterns/pluralize'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink } from '../../patterns'
import { SidePanel } from '../../patterns/SidePanel'
import { FlagAgentMark } from '../notifications/panels/FlagAgentMark'
import { FlagTag } from '../notifications/panels/FlagTag'
import {
  askHref,
  firstSentence,
  flagSeverity,
  flagPages,
  reportName,
  type AgentFlag,
  type FlagPage,
} from '../notifications/panels/agentFlagModel'
import { useOpenAgentFlags } from '../notifications/panels/useAgentFlag'

function pageHere(
  flag: AgentFlag,
  slug: string,
  tab: string | null,
  defaultTab: string | null,
): FlagPage | null {
  return (
    flagPages(flag).find((page) => page.slug === slug && (page.tab ?? defaultTab) === tab) ?? null
  )
}

/** The open agent flags that point at this page of this app: the company on screen first, then blockers, decisions, the rest. */
export function flagsOnPage(
  flags: Iterable<AgentFlag>,
  slug: string,
  tab: string | null,
  entity: string | null,
  defaultTab: string | null = null,
): AgentFlag[] {
  const here = [...flags].filter((flag) => pageHere(flag, slug, tab, defaultTab) !== null)
  const urgency = (flag: AgentFlag) => {
    const severity = flagSeverity(flag)
    return severity === 'blocks' ? 0 : severity === 'decide' ? 1 : 2
  }
  const rank = (flag: AgentFlag) =>
    (entity && pageHere(flag, slug, tab, defaultTab)?.entity !== entity ? 3 : 0) + urgency(flag)
  return here.sort((a, b) => rank(a) - rank(b))
}

/** How many open flags point at this app page (for the phone menu, where the chip doesn't fit). */
export function usePageFlagCount(
  api: ApiClient,
  slug: string,
  tab: string | null,
  entity: string | null,
  defaultTab: string | null = null,
): number {
  const flags = useOpenAgentFlags(api)
  return flags.data ? flagsOnPage(flags.data.values(), slug, tab, entity, defaultTab).length : 0
}

export function PageFlags({
  api,
  slug,
  tab,
  defaultTab = null,
  tabLabel,
  entity,
  chip = true,
  open: openProp,
  onOpenChange,
}: {
  api: ApiClient
  slug: string
  tab: string | null
  /** The page an app link without a tab opens. */
  defaultTab?: string | null
  tabLabel: string
  entity: string | null
  /** False renders only the panel (opened from the phone menu). */
  chip?: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
}) {
  const [openState, setOpenState] = useState(false)
  const open = openProp ?? openState
  const setOpen = (next: boolean) => (onOpenChange ? onOpenChange(next) : setOpenState(next))
  const flags = useOpenAgentFlags(api)
  const here = flags.data ? flagsOnPage(flags.data.values(), slug, tab, entity, defaultTab) : []
  if (!here.length) return null
  // The chip counts the company on screen; flags for other companies on this page are counted apart.
  const onThis = (flag: AgentFlag) =>
    !entity || pageHere(flag, slug, tab, defaultTab)?.entity === entity
  const mine = here.filter(onThis)
  const others = here.length - mine.length
  const blocking = mine.some((flag) => flag.blocks_close)
  const plural = (n: number) => pluralize(n, 'flag')
  // Blocking is said in words too, not only by the red.
  const label = mine.length
    ? `${plural(mine.length)} ${entity ? 'here' : 'on this page'}${blocking ? ' · blocks the close' : ''}${others ? ` · ${others} on other companies` : ''}`
    : `${plural(others)} on other companies`
  return (
    <>
      {chip ? (
        // Coloured by what's on screen: red when a flag here blocks the close, the agent colour when
        // flags point here, quiet when they're all on other companies.
        <Button
          variant="invisible"
          size="small"
          className="flags-chip"
          data-tone={blocking ? 'blocks' : mine.length ? 'here' : 'elsewhere'}
          onClick={() => setOpen(true)}
          aria-haspopup="dialog"
        >
          <Flag aria-hidden size={14} />
          {label}
        </Button>
      ) : null}
      <SidePanel
        open={open}
        onOpenChange={setOpen}
        title={`Flags on ${tabLabel}`}
        subtitle="What agents found on this page. Pick one to go to its figure."
      >
        <ul className="page-flags" aria-label={`Flags on ${tabLabel}`}>
          {here.map((flag) => {
            const page = pageHere(flag, slug, tab, defaultTab)
            const onScreen = Boolean(entity && page?.entity === entity)
            const ask = askHref(flag)
            const severity = flagSeverity(flag)
            const company = flag.entity_label ?? flag.entity
            const where = [
              [reportName(flag), flag.line].filter(Boolean).join(' › '),
              flag.agent.name,
            ]
              .filter(Boolean)
              .join(' · ')
            // The whole flag is the way to it: it opens this page on its company, scrolled to the figure,
            // with the flag's own bar on top.
            const body = (
              <>
                <span className="page-flags__head">
                  {severity ? <FlagTag severity={severity} /> : null}
                  {onScreen ? <span className="flag-tag">On screen</span> : null}
                </span>
                <span className="page-flags__title">
                  {company ? <strong>{company}</strong> : null}
                  {company ? ` · ${flag.title}` : flag.title}
                </span>
                {flag.body ? (
                  <span className="page-flags__why">{firstSentence(flag.body, 160)}</span>
                ) : null}
                <span className="page-flags__where">{where}</span>
              </>
            )
            return (
              <li key={flag.id} className="page-flags__item">
                <FlagAgentMark agent={flag.agent} />
                <div className="page-flags__text">
                  {page ? (
                    <AppLink
                      href={page.href}
                      className="page-flags__main"
                      aria-label={`${onScreen ? 'Go to' : 'Show'} ${company ?? ''} · ${flag.title}`}
                      onClick={() => setOpen(false)}
                    >
                      {body}
                    </AppLink>
                  ) : (
                    <div className="page-flags__main">{body}</div>
                  )}
                  {ask ? (
                    <Button asChild size="small" variant="secondary">
                      <AppLink href={ask} onClick={() => setOpen(false)}>
                        Ask about this
                      </AppLink>
                    </Button>
                  ) : null}
                </div>
              </li>
            )
          })}
        </ul>
      </SidePanel>
    </>
  )
}
