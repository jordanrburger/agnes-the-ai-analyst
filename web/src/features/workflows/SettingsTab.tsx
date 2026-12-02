import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { FactList, useNarrow, type Fact } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { formatUsd } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { boundName, useBoundNames, type BoundNames } from './boundNames'
import { bindingEntries, bindingKindLabel } from './editor/BindingsSection'
import { DEFAULT_MAX_FAILURES } from './editor/SettingsLine'
import { ConsentsSection } from './ConsentsSection'
import { DeputiesSection } from './DeputiesSection'
import { EventWebhookSection } from './EventWebhookSection'
import { HandoverSection } from './HandoverSection'
import { JobGrantSection } from './JobGrantSection'
import { DEFINITION_KEY } from './keys'
import { workflowPage } from './paths'
import { humanize } from './present'
import { WebhookTriggerSection } from './WebhookTriggerSection'
import { mayOperate, type Role } from './useControls'
import type { Definition, Viewer, WorkflowShow } from './types'

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function text(value: unknown): string {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : '—'
}

function amount(value: unknown, format: (number: number) => string): string {
  return typeof value === 'number' ? format(value) : 'Not set'
}

export function aboutFacts(show: WorkflowShow, definition: Definition): Fact[] {
  return [
    { label: 'Name', value: text(show.title ?? definition.workflow) },
    { label: 'Goal', value: text(definition.goal) },
    {
      label: 'Description',
      value:
        typeof definition.description === 'string' && definition.description.trim() !== '' ? (
          <ProseInline source={definition.description.trim()} />
        ) : (
          '—'
        ),
    },
  ]
}

export function limitFacts(definition: Definition, instance = false): Fact[] {
  const budget = record(definition.budget)
  const watch = record(definition.watch)
  return [
    { label: 'Budget', value: amount(budget.usd, formatUsd) },
    { label: 'Time limit', value: amount(budget.minutes, (n) => pluralize(n, 'minute')) },
    { label: 'Token limit', value: amount(budget.tokens, (n) => pluralize(n, 'token')) },
    instance
      ? { label: 'Pauses', value: 'On a lasting error' }
      : {
          label: 'Pause after failed runs',
          value:
            typeof watch.max_failures === 'number'
              ? `${watch.max_failures} in a row`
              : `${DEFAULT_MAX_FAILURES} in a row, the default`,
        },
  ]
}

const NO_NAMES: BoundNames = new Map()

export function bindingFacts(definition: Definition, names: BoundNames = NO_NAMES): Fact[] {
  return bindingEntries(definition).map((entry) => {
    const shown = boundName(names, entry)
    return {
      label: humanize(entry.name),
      value: `${bindingKindLabel(entry.kind)}: ${shown || 'not set'}`,
      title: shown !== entry.value ? entry.value : undefined,
    }
  })
}

function Summary({
  id,
  title,
  facts,
  empty,
  changeHref,
  noChange,
}: {
  id: string
  title: string
  facts: Fact[]
  empty?: string
  changeHref: string | null
  noChange?: string
}) {
  const router = useRouter()
  return (
    <SectionCard
      id={id}
      title={title}
      actions={
        changeHref ? (
          <Button
            variant="secondary"
            size="small"
            aria-label={`Change ${title.toLowerCase()}`}
            onClick={() => void router.navigate({ href: changeHref, replace: true })}
          >
            Change…
          </Button>
        ) : noChange ? (
          <span className="tw:text-sm tw:text-muted-foreground">{noChange}</span>
        ) : undefined
      }
    >
      {facts.length > 0 ? (
        <FactList facts={facts} layout="properties" label={title} />
      ) : (
        <p className="tw:m-0">{empty}</p>
      )}
    </SectionCard>
  )
}

export function SettingsTab({
  api,
  show,
  role,
  viewer,
  canEdit = false,
}: {
  api: ApiClient
  show: WorkflowShow
  role: Role
  viewer: Viewer
  canEdit?: boolean
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const isOwner = role === 'owner'
  const id = show.artifact_id
  const latest = show.versions[0]?.version_number ?? show.version?.version_number ?? null
  const wanted = show.active_version ?? latest
  const loaded = wanted !== null && show.version?.version_number === wanted
  const fetched = useQuery({
    queryKey: DEFINITION_KEY(id, wanted),
    queryFn: async () => (await client.show(id, wanted)).version ?? null,
    enabled: wanted !== null && !loaded,
    retry: false,
  })
  const definition = (loaded ? show.version?.definition : fetched.data?.definition) as
    | Definition
    | null
    | undefined
  const names = useBoundNames(api, definition)
  const narrow = useNarrow()
  const trashed = show.artifact_status === 'trashed'
  const mayChange = canEdit && !trashed && !narrow
  const changeFor = (section: string) =>
    mayChange
      ? `${workflowPage(id, show.instance)}?tab=settings&panel=settings&from=settings&section=${section}`
      : null
  const noChange = mayChange
    ? undefined
    : trashed
      ? 'This workflow is in the trash, so it cannot be changed.'
      : !canEdit
        ? 'You cannot change these settings.'
        : 'Changing needs a wider screen.'

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {definition && (
        <>
          <Summary
            id="workflow-about"
            title="About"
            facts={aboutFacts(show, definition)}
            changeHref={changeFor('about')}
            noChange={noChange}
          />
          <Summary
            id="workflow-limits"
            title="Limits"
            facts={limitFacts(definition, show.instance === true)}
            changeHref={changeFor('limits')}
            noChange={noChange}
          />
          <Summary
            id="workflow-used-values"
            title="Used values"
            facts={bindingFacts(definition, names)}
            empty="This workflow uses no values."
            changeHref={changeFor('values')}
            noChange={noChange}
          />
        </>
      )}
      {show.instance ? (
        <JobGrantSection
          api={api}
          show={show}
          viewer={viewer}
          canGrant={mayOperate(show, role, 'grant_job')}
        />
      ) : null}
      {show.instance ? null : (
        <ConsentsSection api={api} show={show} viewer={viewer} isOwner={isOwner} />
      )}
      <DeputiesSection api={api} show={show} viewer={viewer} isOwner={isOwner} />
      {isOwner && <WebhookTriggerSection api={api} show={show} />}
      {isOwner && <EventWebhookSection api={api} show={show} />}
      {isOwner && <HandoverSection api={api} show={show} />}
    </div>
  )
}
