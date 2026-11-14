import { Button, Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { AppLink, IndexSection, ResourceName, TagChip, type QueryLike } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { peopleApi, unitsKey } from '../people/api'
import { flattenUnits, isAgentLed, type UnitNode } from '../people/model'
import { DIRECTORY_SYNC_KEY } from './syncApi'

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
  if (values.get('features.people') === true && values.has('capabilities.help_counts'))
    rows.push({
      key: 'capabilities.help_counts',
      title: 'Help Records',
      about:
        'Show help counts on cards. Counts are for everyone; the records only for the two people involved.',
      value: onOff(values.get('capabilities.help_counts'), true),
    })
  return rows
}

const SYNC_KEY = 'directory.sync.enabled'

const SYNC_ABOUT =
  'Reads managers, titles and units from the identity provider next to its groups. Needs User.Read.All (Entra), okta.users.read (Okta) or admin.directory.user.readonly (Google).'

function SyncToggle({ api, checked }: { api: ApiClient; checked: boolean }) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (on: boolean) =>
      unwrap(
        api.POST('/api/admin/server-config', {
          body: {
            sections: { directory: { sync: { enabled: on } } },
            confirm_danger: false,
            confirm_connection_change: false,
            confirm_widen: false,
            acknowledge_subprocessor: false,
          },
        }),
      ),
    onSuccess: (_result, on) =>
      toast.success(on ? 'Directory sync is on.' : 'Directory sync is off.'),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: DIRECTORY_SETTINGS_KEY })
      void queryClient.invalidateQueries({ queryKey: DIRECTORY_SYNC_KEY })
    },
  })
  return (
    <Switch
      aria-label="Directory sync"
      checked={checked}
      disabled={save.isPending}
      onCheckedChange={(on) => save.mutate(on)}
    />
  )
}

function switchRows(values: ReadonlyMap<string, unknown>, api: ApiClient): SettingRow[] {
  const rows: SettingRow[] = []
  if (values.has('features.people'))
    rows.push({
      key: 'features.people',
      title: 'People',
      about:
        'The whole org structure: People, Units and Reporting lines, Job Descriptions, agents in units, corrections, Capabilities and Help Records. It opens the directory too.',
      value: onOff(values.get('features.people'), false),
    })
  if (values.get('features.people') === true && values.has(SYNC_KEY))
    rows.push({
      key: SYNC_KEY,
      title: 'Directory sync',
      about: SYNC_ABOUT,
      value: <SyncToggle api={api} checked={values.get(SYNC_KEY) === true} />,
    })
  return rows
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
  changeFor,
}: {
  id: string
  title: string
  meta: ReactNode
  query: QueryLike<SettingRow[]>
  change: boolean
  changeFor?: (row: SettingRow) => boolean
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
                quick: (row: SettingRow) =>
                  changeFor && !changeFor(row) ? null : (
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
        title="Switch"
        meta="The org structure this instance shows."
        query={derived((data) => switchRows(data, api))}
        change
        changeFor={(row) => row.key !== SYNC_KEY}
      />
    </>
  )
}
