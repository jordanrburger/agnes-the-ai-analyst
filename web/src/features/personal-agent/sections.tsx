import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  CollapsibleList,
  FactList,
  LongList,
  matchesAllTerms,
  Note,
  QUICK_FILTER_THRESHOLD,
  StateView,
  Timestamp,
  type DetailHeader,
  type DetailSection,
  type Fact,
} from '../../patterns'
import type { FormSection, FormSections, FormValues, SelectOption } from '../../patterns/FormPage'

import type { AgentSettings, AgentStatus, Digest, Rule } from './api'
import {
  agentState,
  DEFAULT_ZONE,
  digestLabel,
  dispositionText,
  settingsValues,
  wakeStateText,
} from './format'
import { pluralize } from '../../patterns/pluralize'
import { formatUsd } from '../../patterns/numberFormat'

export function agentHeader(
  status: AgentStatus,
  busy: boolean,
  onTogglePause: () => void,
  conversationAgentId: string | null = null,
  back: { href: string; label: string } = {
    href: '/settings/notifications',
    label: 'Back to Settings',
  },
): DetailHeader {
  const userPaused = status.pause_reason === 'user'
  const canToggle = status.provisioned && (status.pause_reason === null || userPaused)
  return {
    eyebrow: 'Settings',
    back,
    title: 'Artifact updates',
    subtitle: 'Watches the artifacts you follow and tells you only about changes that matter.',
    primaryAction: conversationAgentId ? (
      <Button
        onClick={() =>
          window.location.assign(`/chat?agent=${encodeURIComponent(conversationAgentId)}`)
        }
      >
        Open conversation
      </Button>
    ) : undefined,
    secondaryAction: canToggle ? (
      <Button variant="secondary" disabled={busy} onClick={onTogglePause}>
        {userPaused ? 'Resume agent' : 'Pause agent'}
      </Button>
    ) : undefined,
  }
}

export function agentNotes(status: AgentStatus) {
  if (status.pause_reason !== 'budget') return null
  return (
    <Note tone="warn">
      Your agent has used this month’s budget and starts again next month. Nothing is lost: changes
      wait for it.
    </Note>
  )
}

function usd(amount: number): string {
  return amount > 0 && amount < 0.01 ? 'under $0.01' : formatUsd(amount)
}

function statusFacts(status: AgentStatus): Fact[] {
  const { spend } = status
  return [
    { label: 'Agent', value: agentState(status) },
    {
      label: 'Spent this month',
      value: `${usd(spend.settled_usd)} of ${usd(spend.cap_usd)}`,
    },
    { label: 'Waiting for digest', value: String(status.pending_digest_items) },
    { label: 'Reported missed', value: String(status.missed_reports) },
  ]
}

function zoneOptions(settings: AgentSettings): SelectOption[] {
  const names = new Set<string>([...Intl.supportedValuesOf('timeZone'), 'UTC'])
  if (settings.timezone_source === 'personal') names.add(settings.timezone)
  const zones = [...names].sort().map((name) => ({ value: name, label: name.replace(/_/g, ' ') }))
  const inherited = settings.timezone_source === 'instance_default' ? ` (${settings.timezone})` : ''
  return [{ value: DEFAULT_ZONE, label: `Use instance default${inherited}` }, ...zones]
}

function settingsSection(
  settings: AgentSettings,
  onSave: (values: FormValues) => Promise<unknown>,
): FormSection {
  const inheritedTime = settings.digest_local_time_source === 'instance_default'
  return {
    id: 'agent-settings',
    title: 'Following and digest',
    fields: [
      {
        kind: 'toggle',
        name: 'auto_follow',
        label: 'Follow artifacts automatically',
        help: 'Follow what you create, publish, comment on or are mentioned in.',
      },
      {
        kind: 'text',
        name: 'digest_local_time',
        label: 'Digest time',
        placeholder: inheritedTime ? settings.digest_local_time : 'HH:MM',
        pattern: { regex: '^([01]\\d|2[0-3]):[0-5]\\d$', message: 'Use HH:MM, for example 08:00.' },
        help: (values) =>
          values.digest_local_time
            ? 'Your own time. Clear it to follow the instance default.'
            : 'Follows the instance default. Type a time to choose your own.',
      },
      {
        kind: 'select',
        name: 'timezone',
        label: 'Time zone',
        options: zoneOptions(settings),
        help: (values) =>
          values.timezone && values.timezone !== DEFAULT_ZONE
            ? 'Your own time zone. Choose the instance default to follow it again.'
            : 'Follows the instance default. Pick a time zone to choose your own.',
      },
    ],
    values: settingsValues(settings),
    onSubmit: onSave,
  }
}

function proposalFacts(
  rules: Rule[],
  deciding: string | null,
  onConfirm: (ruleId: string) => void,
  onReject: (ruleId: string) => void,
): Fact[] {
  return rules.map((rule) => ({
    label: rule.action === 'remove' ? 'Proposed removal' : 'Proposed rule',
    value: (
      <>
        <span>{rule.text}</span>{' '}
        <Button size="small" disabled={deciding === rule.id} onClick={() => onConfirm(rule.id)}>
          Confirm
        </Button>{' '}
        <Button
          variant="secondary"
          size="small"
          disabled={deciding === rule.id}
          onClick={() => onReject(rule.id)}
        >
          Reject
        </Button>
      </>
    ),
    key: rule.id,
  }))
}

function rulesBody(
  rules: Rule[],
  deciding: string | null,
  onConfirm: (ruleId: string) => void,
  onReject: (ruleId: string) => void,
) {
  const live = rules.filter((rule) => rule.state !== 'proposed')
  const proposed = rules.filter((rule) => rule.state === 'proposed')
  return (
    <>
      {proposed.length > 0 && (
        <>
          <p>Your agent proposed these changes. Nothing changes until you confirm.</p>
          <FactList
            facts={proposalFacts(proposed, deciding, onConfirm, onReject)}
            layout="columns"
          />
        </>
      )}
      {live.length === 0 ? (
        <StateView
          state="empty"
          message="No standing rules. Ask your agent in a chat to propose one, for example “tell me when the pricing artifact changes”."
        />
      ) : (
        <>
          <FactList
            layout="columns"
            facts={live.map((rule) => ({
              label: `Rule ${rule.version}`,
              value: rule.text,
              key: rule.id,
            }))}
          />
          <p>To change or remove a rule, ask your agent in a chat.</p>
        </>
      )}
    </>
  )
}

function wakesBody(status: AgentStatus) {
  if (status.batches.length === 0) return <StateView state="empty" message="No checks yet." />
  return (
    <FactList
      layout="columns"
      facts={status.batches.map((wake) => ({
        label: wakeStateText(wake),
        value: (
          <>
            <Timestamp value={wake.created_at} /> — {pluralize(wake.events, 'event', 'events')}:{' '}
            {dispositionText(wake.dispositions)}
          </>
        ),
        key: wake.id,
      }))}
    />
  )
}

function itemFacts(digest: Digest): Fact[] {
  return digest.items.map((item) => ({
    label: item.artifact_title ?? item.artifact_id,
    value: item.artifact_url ? (
      <AppLink href={item.artifact_url}>{item.summary}</AppLink>
    ) : (
      item.summary
    ),
    key: item.id,
  }))
}

function skippedFacts(
  digest: Digest,
  reporting: string | null,
  onReport: (eventId: string) => void,
): Fact[] {
  return digest.skipped.map((event) => ({
    label: `Skipped: ${event.artifact_title ?? event.artifact_id}`,
    value: event.reported ? (
      'Reported as missed'
    ) : (
      <Button
        variant="secondary"
        size="small"
        disabled={reporting === event.event_id}
        onClick={() => onReport(event.event_id)}
      >
        Report a missed change
      </Button>
    ),
    key: event.event_id,
  }))
}

function filteredFacts(facts: Fact[], noun: { one: string; other: string }) {
  return (
    <LongList
      rows={facts}
      noun={noun}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(fact, term) => matchesAllTerms([fact.label, String(fact.key ?? '')], term)}
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <FactList facts={visible} layout="columns" />
        )
      }
    </LongList>
  )
}

function digestDetail(
  digest: Digest,
  reporting: string | null,
  onReport: (eventId: string) => void,
) {
  return (
    <>
      {digest.items.length > 0 && filteredFacts(itemFacts(digest), { one: 'item', other: 'items' })}
      {digest.skipped.length > 0 &&
        filteredFacts(skippedFacts(digest, reporting, onReport), {
          one: 'skipped change',
          other: 'skipped changes',
        })}
      {digest.unavailable_count > 0 && (
        <p>
          {pluralize(
            digest.unavailable_count,
            'item no longer available',
            'items no longer available',
          )}
        </p>
      )}
    </>
  )
}

export type DigestsQuery = {
  data: Digest[] | undefined
  isPending: boolean
  isError: boolean
  refetch: () => unknown
}

function digestsBody(
  digests: DigestsQuery,
  reporting: string | null,
  onReport: (eventId: string) => void,
) {
  if (digests.isError)
    return (
      <StateView
        state="failed"
        message="Your digests could not be loaded."
        action={
          <Button variant="secondary" onClick={() => void digests.refetch()}>
            Try again
          </Button>
        }
      />
    )
  if (digests.isPending || digests.data === undefined)
    return <StateView state="loading" message="Loading digests…" />
  if (digests.data.length === 0)
    return (
      <StateView
        state="empty"
        message="No digests yet. One arrives on a day your agent has something to report."
      />
    )
  return (
    <LongList
      rows={digests.data}
      noun={{ one: 'digest', other: 'digests' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(digest, term) =>
        matchesAllTerms(
          [
            digest.local_date,
            ...digest.items.map((item) => `${item.artifact_title ?? ''} ${item.summary}`),
          ],
          term,
        )
      }
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <CollapsibleList
            search={{ elsewhere: 'The LongList around it searches every digest.' }}
            label="Daily digests"
            initialCount={visible.length}
            items={visible.map((digest) => ({
              id: digest.id,
              summary: (
                <>
                  {digestLabel(digest)} (<Timestamp value={digest.created_at} />)
                </>
              ),
              detail: digestDetail(digest, reporting, onReport),
            }))}
          />
        )
      }
    </LongList>
  )
}

export function agentSections({
  status,
  settings,
  digests,
  opened,
  form,
  reporting,
  deciding,
  onSaveSettings,
  onReport,
  onConfirmRule,
  onRejectRule,
  standing,
}: {
  status: AgentStatus
  settings: AgentSettings | undefined
  digests: DigestsQuery
  opened: Digest | undefined
  form: FormSections
  reporting: string | null
  deciding: string | null
  onSaveSettings: (values: FormValues) => Promise<unknown>
  onReport: (eventId: string) => void
  onConfirmRule: (ruleId: string) => void
  onRejectRule: (ruleId: string) => void
  standing?: ReactNode
}): DetailSection[] {
  const sections: DetailSection[] = [
    {
      id: 'status',
      title: 'Status',
      body: <FactList facts={statusFacts(status)} layout="columns" />,
    },
  ]
  if (settings) {
    sections.push({
      id: 'settings',
      title: 'Following and digest',
      body: form.body(
        settingsSection(settings, onSaveSettings),
        JSON.stringify(settingsValues(settings)),
      ),
    })
  }
  if (opened) {
    sections.push({
      id: 'opened-digest',
      title: `Digest of ${opened.local_date}`,
      body: digestDetail(opened, reporting, onReport),
    })
  }
  sections.push(
    standing === undefined
      ? {
          id: 'rules',
          title: 'Rules',
          body: rulesBody(status.rules, deciding, onConfirmRule, onRejectRule),
        }
      : { id: 'standing-instructions', title: 'Standing instructions', body: standing },
    { id: 'wakes', title: 'Recent checks', body: wakesBody(status) },
    { id: 'digests', title: 'Daily digests', body: digestsBody(digests, reporting, onReport) },
  )
  return sections
}
