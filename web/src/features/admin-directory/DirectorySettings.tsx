import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { AppLink, IndexSection, ResourceName, TagChip, type QueryLike } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { peopleApi, unitsKey } from '../people/api'
import { flattenUnits, isAgentLed, type UnitNode } from '../people/model'

const PRIVACY_HREF = '/admin/server-config/privacy'

export function settingHref(key: string): string {
  return `${PRIVACY_HREF}#setting-${key.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`
}

export const SETTINGS_PATH =
  'Admin → Instance settings → Privacy & data kept → Advanced → Optional pages'

export const DIRECTORY_SETTINGS_KEY = ['admin-directory', 'settings'] as const

interface SettingRow {
  key: string
  title: string
  about: string
  value: ReactNode
}

function groupsOf(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function onOff(value: unknown, fallback: boolean): string {
  return (typeof value === 'boolean' ? value : fallback) ? 'On' : 'Off'
}

function settingRows(values: ReadonlyMap<string, unknown>): SettingRow[] {
  const rows: SettingRow[] = []
  if (values.get('features.people') === true && values.has('people.hidden_groups')) {
    const hidden = groupsOf(values.get('people.hidden_groups'))
    rows.push({
      key: 'people.hidden_groups',
      title: 'Who is listed in People',
      about:
        'Every human account the directory knows, plus accounts it does not as “Not in the directory”. Members of these groups are left out.',
      value:
        hidden.length > 0 ? (
          <>
            {hidden.map((group) => (
              <TagChip key={group}>{group}</TagChip>
            ))}
          </>
        ) : (
          'Nobody is left out'
        ),
    })
  }
  if (values.get('features.capabilities') === true && values.has('capabilities.help_counts'))
    rows.push({
      key: 'capabilities.help_counts',
      title: 'Help Records',
      about:
        'Show help counts on cards. Counts are for everyone; the records only for the two people involved.',
      value: onOff(values.get('capabilities.help_counts'), true),
    })
  return rows
}

const SWITCHES: readonly { key: string; title: string; about: string }[] = [
  {
    key: 'features.directory',
    title: 'Directory',
    about: 'Where people sit in the company: imports, admin edits and the directory sync.',
  },
  {
    key: 'features.people',
    title: 'People',
    about: 'The People, Units and Reporting lines pages, Job Descriptions and agents in units.',
  },
  {
    key: 'features.directory_sync',
    title: 'Directory sync',
    about: 'Reads managers, titles and units from the identity provider next to its groups.',
  },
  {
    key: 'features.capabilities',
    title: 'Capabilities',
    about: 'What people and agents can be asked for, confirmed by the people they helped.',
  },
]

export function missingPrerequisite(
  key: string,
  values: ReadonlyMap<string, unknown>,
): string | null {
  const directory = values.get('features.directory') === true
  const people = values.get('features.people') === true
  if (key === 'features.people' || key === 'features.directory_sync')
    return directory ? null : 'Directory'
  if (key === 'features.capabilities') {
    if (!people) return 'People'
    return directory ? null : 'Directory'
  }
  return null
}

function switchRows(values: ReadonlyMap<string, unknown>): SettingRow[] {
  return SWITCHES.filter((item) => values.has(item.key)).map((item) => {
    const missing = missingPrerequisite(item.key, values)
    const state = onOff(values.get(item.key), false)
    return {
      ...item,
      value: missing ? `${state} · needs ${missing}, which is off` : state,
    }
  })
}

function agentRows(units: readonly UnitNode[]): SettingRow[] {
  const led = flattenUnits(units).filter(isAgentLed)
  const agents = units.reduce((sum, unit) => sum + unit.agent_count, 0)
  return [
    {
      key: 'agents-in-units',
      title: 'Agents in units and reporting lines',
      about:
        'Each agent sits in its own unit, else under the agent it works for, else in its owner’s unit.',
      value: pluralize(agents, 'ready agent'),
    },
    {
      key: 'agent-led-units',
      title: 'Agent-led units',
      about: 'An agent may lead a unit of agents; its accountable person answers for it.',
      value: led.length > 0 ? pluralize(led.length, 'unit') : 'None yet',
    },
    {
      key: 'leaver',
      title: 'When an accountable person leaves',
      about:
        'Their agents wait for an admin here, who transfers each to the backup or the manager.',
      value: 'Queued for an admin · never automatic',
    },
  ]
}

export function useSettingValues(api: ApiClient) {
  return useQuery({
    queryKey: DIRECTORY_SETTINGS_KEY,
    queryFn: async () => {
      const response = await unwrap(api.GET('/api/admin/server-config/settings'))
      return new Map(response.settings.map((entry) => [entry.key, entry.value]))
    },
  })
}

function SettingsSection({
  id,
  title,
  meta,
  query,
  change,
}: {
  id: string
  title: string
  meta: ReactNode
  query: QueryLike<SettingRow[]>
  change: boolean
}) {
  return (
    <IndexSection
      anchorId={id}
      title={title}
      meta={meta}
      query={query}
      body={{
        columns: [
          {
            id: 'setting',
            header: 'Setting',
            cell: (row) => <ResourceName title={row.title} meta={row.about} />,
          },
          { id: 'value', header: 'Now', cell: (row) => row.value, col: { width: '260px' } },
        ],
        rowKey: (row) => row.key,
        ...(change
          ? {
              rowActions: {
                quick: (row: SettingRow) => (
                  <Button asChild variant="secondary" size="small">
                    <AppLink href={settingHref(row.key)}>Change</AppLink>
                  </Button>
                ),
                label: (row: SettingRow) => `Change ${row.title}`,
              },
            }
          : {}),
        messages: {
          loading: `Loading ${title.toLowerCase()}…`,
          empty: 'Nothing to show on this instance.',
          failed: `${title} did not load.`,
        },
      }}
    />
  )
}

export function DirectorySettings({ api }: { api: ApiClient }) {
  const values = useSettingValues(api)
  const peopleOn = values.data?.get('features.people') === true
  const units = useQuery({
    queryKey: unitsKey,
    queryFn: peopleApi.units,
    retry: false,
    enabled: peopleOn,
  })
  const derived = <T,>(build: (data: ReadonlyMap<string, unknown>) => T[]) => ({
    ...values,
    data: values.data ? build(values.data) : undefined,
    refetch: () => void values.refetch(),
  })
  return (
    <>
      {peopleOn && (
        <SettingsSection
          id="directory-settings"
          title="Settings"
          meta={
            <>
              Changed in <AppLink href={PRIVACY_HREF}>{SETTINGS_PATH}</AppLink>.
            </>
          }
          query={derived(settingRows)}
          change
        />
      )}
      {peopleOn && (
        <SettingsSection
          id="directory-agents"
          title="Agents in the directory"
          meta="Where agents sit beside the people who answer for them."
          query={{
            ...units,
            data: units.data ? agentRows(units.data.units) : undefined,
            refetch: () => void units.refetch(),
          }}
          change={false}
        />
      )}
      <SettingsSection
        id="directory-switches"
        title="Switches"
        meta="The parts of the directory this instance shows."
        query={derived(switchRows)}
        change
      />
    </>
  )
}
