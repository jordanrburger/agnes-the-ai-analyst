import { FormGroup, Label, Select, TextInput } from '@keboola/design'
import { AppLink, Note } from '../../patterns'
import { passwordTooShort } from '../password/policy'
import type { DataSource, SourceSettings } from './api'

export const DEFAULT_SOURCE: SourceSettings = {
  dataSource: 'keboola',
  keboolaUrl: '',
  keboolaToken: '',
  bigqueryProject: '',
  bigqueryLocation: 'us',
}

const SOURCES: { value: DataSource; label: string }[] = [
  { value: 'keboola', label: 'Keboola' },
  { value: 'bigquery', label: 'BigQuery' },
]

function isDataSource(value: string): value is DataSource {
  return SOURCES.some((s) => s.value === value)
}

export interface AdminFields {
  email: string
  password: string
}

export function AdminStep({
  value,
  onChange,
}: {
  value: AdminFields
  onChange: (next: AdminFields) => void
}) {
  return (
    <>
      <FormGroup>
        <Label htmlFor="fts-admin-email">Email</Label>
        <TextInput
          id="fts-admin-email"
          type="email"
          value={value.email}
          onValueChange={(email) => onChange({ ...value, email })}
          placeholder="admin@company.com"
          autoComplete="username"
          required
          autoFocus
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="fts-admin-password">Password</Label>
        <TextInput
          id="fts-admin-password"
          type="password"
          value={value.password}
          onValueChange={(password) => onChange({ ...value, password })}
          placeholder="Min. 8 characters"
          autoComplete="new-password"
          required
        />
      </FormGroup>
    </>
  )
}

export function checkAdmin({ email, password }: AdminFields): string | null {
  if (!email.trim()) return 'Enter the admin email address.'
  if (passwordTooShort(password))
    return 'The password needs at least 8 characters, not counting spaces at the start or end.'
  return null
}

/** Data-source fields; the wizard here and the /home onboarding both render it. */
export function DataSourceStep({
  value,
  onChange,
}: {
  value: SourceSettings
  onChange: (next: SourceSettings) => void
}) {
  const field = (key: keyof SourceSettings) => (next: string) => onChange({ ...value, [key]: next })
  return (
    <>
      <FormGroup>
        <Label htmlFor="fts-source">Data Source</Label>
        <Select
          id="fts-source"
          aria-label="Data Source"
          items={SOURCES}
          value={value.dataSource}
          onValueChange={(next) =>
            next && isDataSource(next) && onChange({ ...value, dataSource: next })
          }
        />
      </FormGroup>
      <Note tone="neutral">
        Need to load files instead? There's no CSV connector — skip this step and upload documents
        into a Collection in the <AppLink href="/library">Library</AppLink> once you're signed in.
      </Note>
      {value.dataSource === 'keboola' ? (
        <>
          <FormGroup>
            <Label htmlFor="fts-keboola-url">Keboola URL</Label>
            <TextInput
              id="fts-keboola-url"
              value={value.keboolaUrl}
              onValueChange={field('keboolaUrl')}
              placeholder="https://connection.keboola.com"
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="fts-keboola-token">Storage API Token</Label>
            <TextInput
              id="fts-keboola-token"
              type="password"
              value={value.keboolaToken}
              onValueChange={field('keboolaToken')}
              placeholder="Your Keboola storage token"
              autoComplete="off"
            />
          </FormGroup>
        </>
      ) : (
        <>
          <FormGroup>
            <Label htmlFor="fts-bq-project">GCP Project</Label>
            <TextInput
              id="fts-bq-project"
              value={value.bigqueryProject}
              onValueChange={field('bigqueryProject')}
              placeholder="my-gcp-project"
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="fts-bq-location">Location</Label>
            <TextInput
              id="fts-bq-location"
              value={value.bigqueryLocation}
              onValueChange={field('bigqueryLocation')}
              placeholder="us"
            />
          </FormGroup>
        </>
      )}
    </>
  )
}

export function checkSource(value: SourceSettings): string | null {
  if (value.dataSource === 'keboola' && (!value.keboolaUrl.trim() || !value.keboolaToken.trim()))
    return 'Enter the Keboola URL and the Storage API token.'
  if (value.dataSource === 'bigquery' && !value.bigqueryProject.trim())
    return 'Enter the GCP project.'
  return null
}
