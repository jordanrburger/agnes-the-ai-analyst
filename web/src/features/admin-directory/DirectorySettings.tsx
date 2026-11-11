import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { AppLink, IndexSection, ResourceName, TagChip } from '../../patterns'

const PRIVACY_HREF = '/admin/server-config/privacy'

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
  if (values.has('people.hidden_groups')) {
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
  if (values.has('capabilities.help_counts'))
    rows.push({
      key: 'capabilities.help_counts',
      title: 'Help Records',
      about:
        'Show help counts on cards. Counts are for everyone; the records only for the two people involved.',
      value: onOff(values.get('capabilities.help_counts'), true),
    })
  return rows
}

export function DirectorySettings({ api }: { api: ApiClient }) {
  const settings = useQuery({
    queryKey: DIRECTORY_SETTINGS_KEY,
    queryFn: async () => {
      const response = await unwrap(api.GET('/api/admin/server-config/settings'))
      return settingRows(new Map(response.settings.map((entry) => [entry.key, entry.value])))
    },
  })
  return (
    <IndexSection
      anchorId="directory-settings"
      title="Settings"
      meta="Changed in Admin → Settings → Privacy."
      query={{ ...settings, refetch: () => void settings.refetch() }}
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
        rowActions: {
          quick: () => (
            <Button asChild variant="secondary" size="small">
              <AppLink href={PRIVACY_HREF}>Change</AppLink>
            </Button>
          ),
          label: (row) => `Change ${row.title}`,
        },
        messages: {
          loading: 'Loading settings…',
          empty: 'No People settings on this instance.',
          failed: 'The People settings did not load.',
        },
      }}
    />
  )
}
