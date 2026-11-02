import { Button } from '@keboola/design'
import { CheckIcon, Lock, PlusIcon } from '@keboola/design/icons'
import {
  AppLink,
  AuthorTrust,
  SIGN_IN_WORDS,
  SignInStatus,
  STATUS_WORDS,
  type CardContext,
  type IndexGroup,
  type IndexOrdering,
} from '../../patterns'
import { agentsState, stackAnchor } from './AgentsUseIt'
import { cardDescription, detailsLink, EntryMark, type ColumnContext } from './columns'
import { displayName } from './display'
import { signInState, type Entry, type ViewId } from './types'

const FIRST_SENTENCE = /^(.+?[.!?])(\s|$)/

export function whatItDoes(entry: Entry): string {
  const own = entry.page.what_it_does?.trim()
  if (own) return own
  const text = cardDescription(entry).replace(/\s+/g, ' ').trim()
  return FIRST_SENTENCE.exec(text)?.[1] ?? text
}

export function CatalogAction({ entry, ctx }: { entry: Entry; ctx: ColumnContext }) {
  const name = displayName(entry)
  if (entry.section.key === 'mcp_source') {
    const signIn = signInState(entry)
    if (signIn === 'needed' || signIn === 'expired')
      return (
        <span className="catalog-row__signin">
          <SignInStatus state={signIn} />
          <Button
            type="button"
            variant="secondary"
            size="small"
            aria-label={`${signIn === 'expired' ? 'Reconnect' : 'Sign in to'} ${name}`}
            onClick={() => ctx.onDetails(entry)}
          >
            {signIn === 'expired' ? 'Reconnect' : 'Sign in'}
          </Button>
        </span>
      )
    return (
      <span className="catalog-row__state">
        {signIn === 'connected' ? SIGN_IN_WORDS.connected : STATUS_WORDS.ready}
      </span>
    )
  }
  const state = agentsState(entry)
  if (state.mode === 'toggle')
    return state.on ? (
      <Button
        type="button"
        variant="invisible"
        size="small"
        aria-label={`Remove ${name} from your agents`}
        {...stackAnchor(true)}
        title="Remove from your agents"
        onClick={() => ctx.onToggleAgents(entry, false)}
      >
        <CheckIcon aria-hidden size={16} />
        Added
      </Button>
    ) : (
      <Button
        type="button"
        variant="secondary"
        size="small"
        aria-label={`Add ${name} to your agents`}
        onClick={() => ctx.onToggleAgents(entry, true)}
        {...stackAnchor(false)}
      >
        <PlusIcon aria-hidden size={16} />
        Add
      </Button>
    )
  if (state.mode === 'always' || (state.mode === 'locked' && state.on))
    return (
      <span className="catalog-row__state" title="Required by your admin">
        <Lock aria-hidden size={14} />
        Always on
      </span>
    )
  return (
    <span className="catalog-row__state" title={state.mode === 'locked' ? state.reason : undefined}>
      Not available
    </span>
  )
}

export function Provenance({ entry, iconOnly = false }: { entry: Entry; iconOnly?: boolean }) {
  if (entry.section.key === 'mcp_source') return null
  if (entry.page.trust_level === 'org' || entry.page.marketplace_builtin)
    return (
      <AuthorTrust
        level="verified"
        title="Verified: published by your organization"
        iconOnly={iconOnly}
      />
    )
  if (entry.page.verified) return <AuthorTrust level="verified" iconOnly={iconOnly} />
  return null
}

export function catalogRow(ctx: ColumnContext) {
  return (entry: Entry, _context: CardContext) => (
    <div className="catalog-row">
      <EntryMark entry={entry} size={40} />
      <span className="catalog-row__text">
        <span className="catalog-row__name">
          <AppLink href={ctx.detailsHref(entry)} data-card-title {...detailsLink(entry, ctx)}>
            {displayName(entry)}
          </AppLink>
          <Provenance entry={entry} iconOnly />
        </span>
        <span className="catalog-row__line" title={whatItDoes(entry)}>
          {whatItDoes(entry)}
        </span>
      </span>
      <span className="catalog-row__end">
        <CatalogAction entry={entry} ctx={ctx} />
      </span>
    </div>
  )
}

const official = (entry: Entry) =>
  entry.page.trust_level === 'org' || entry.page.marketplace_builtin || entry.page.verified

const needsYou = (entry: Entry) => {
  const signIn = signInState(entry)
  return signIn === 'needed' || signIn === 'expired'
}

const byName = (a: Entry, b: Entry) => displayName(a).localeCompare(displayName(b))

const recommended = (a: Entry, b: Entry) =>
  Number(official(b)) - Number(official(a)) || byName(a, b)

export function catalogOrder(rows: readonly Entry[]): Entry[] {
  return [...rows].sort(recommended)
}

export const CATALOG_ORDERINGS: IndexOrdering<Entry>[] = [
  { id: 'recommended', label: 'Recommended', compare: recommended },
  { id: 'name_asc', label: 'Name A–Z', compare: byName },
  { id: 'name_desc', label: 'Name Z–A', compare: (a, b) => byName(b, a) },
]

export const CATALOG_DEFAULT_ORDER = CATALOG_ORDERINGS[0]!.id

const KIND_GROUPS: readonly { key: string; section: string; label: string }[] = [
  { key: 'skills', section: 'skill', label: 'Skills' },
  { key: 'plugins', section: 'plugin', label: 'Plugins' },
  { key: 'connections', section: 'mcp_source', label: 'Connections' },
]

export function catalogGroups(
  slice: ViewId | null,
  rows: readonly Entry[],
): IndexGroup<Entry>[] | undefined {
  if (slice !== null && slice !== 'connections') return undefined
  const waiting = rows.filter(needsYou)
  const rest = rows.filter((row) => !needsYou(row))
  const signin = { key: 'signin', label: 'Needs your sign-in', rows: waiting }
  if (slice === 'connections')
    return [signin, { key: 'ready', label: 'Ready to use', rows: rest }].filter(
      (group) => group.rows.length > 0,
    )
  const kinds = KIND_GROUPS.map(({ key, section, label }) => ({
    key,
    label,
    rows: rest.filter((row) => row.section.key === section),
  })).filter((group) => group.rows.length > 0)
  if (waiting.length === 0 && kinds.length < 2) return undefined
  return [signin, ...kinds].filter((group) => group.rows.length > 0)
}
