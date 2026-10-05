import {
  Alert,
  Badge,
  Button,
  ButtonInline,
  Checkbox,
  Label,
  PasswordInput,
  TextInput,
} from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { StateView } from '../../patterns'
import { McpIcon } from './McpIcon'
import type {
  CatalogEntry,
  DiscoveredTool,
  Group,
  OAuthClientConfigRequest,
  OAuthDiscoveryDetail,
} from './types'

const STACK = 'tw:flex tw:flex-col tw:gap-3'
const NOTE = { color: 'var(--ds-text-secondary)', fontSize: 13, margin: 0 } as const
const TWO_LINES = {
  display: '-webkit-box',
  WebkitLineClamp: 2,
  WebkitBoxOrient: 'vertical',
  overflow: 'hidden',
} as const

export function StepHeading({ entry, children }: { entry: CatalogEntry; children?: string }) {
  return (
    <div className="tw:flex tw:items-center tw:gap-3">
      <McpIcon slug={entry.slug} name={entry.name} size={40} />
      <p style={{ ...NOTE, color: 'var(--ds-text-primary)' }}>{children ?? entry.description}</p>
    </div>
  )
}

export function StepError({
  message,
  link,
}: {
  message: string | null
  link: { label: string; href: string } | null
}) {
  if (!message) return null
  return (
    <Alert
      variant="error"
      hideIcon
      actions={
        link ? (
          <Button asChild variant="outline" size="small">
            <a href={link.href} target="_blank" rel="noopener noreferrer">
              {link.label}
            </a>
          </Button>
        ) : undefined
      }
    >
      {message}
    </Alert>
  )
}

export const CONNECT_FORM_ID = 'connect-form'
export const OAUTH_MANUAL_FORM_ID = 'oauth-manual-form'

export interface ConnectFormProps {
  entry: CatalogEntry
  brand: string
  onSubmit: (token: string) => void
}

export function ConnectForm({ entry, brand, onSubmit }: ConnectFormProps) {
  const [token, setToken] = useState('')
  return (
    <form
      id={CONNECT_FORM_ID}
      className={STACK}
      onSubmit={(event) => {
        event.preventDefault()
        onSubmit(token)
      }}
    >
      <StepHeading entry={entry} />
      {entry.auth_type === 'none' && (
        <p style={NOTE}>
          No credentials needed. {brand} connects directly and runs a quick connection test.
        </p>
      )}
      {entry.auth_type === 'bearer' && (
        <div className="tw:flex tw:flex-col tw:gap-1.5">
          <Label htmlFor="connect-token">API token</Label>
          <PasswordInput
            id="connect-token"
            value={token}
            placeholder={`Paste your ${entry.name} token`}
            autoComplete="off"
            allowPasswordToggle
            passwordToggleLabel="API token"
            onValueChange={setToken}
          />
          <p style={NOTE}>
            Stored encrypted in {brand}'s credential vault and shared by everyone using this
            connection. See the{' '}
            <a href={entry.docs_url} target="_blank" rel="noopener noreferrer">
              {entry.name} docs
            </a>{' '}
            for where to generate one.
          </p>
        </div>
      )}
      {entry.auth_type === 'oauth' && (
        <p style={NOTE}>
          This registers {entry.name} on the instance. An OAuth token belongs to a person, so nobody
          is connected yet. Each analyst, including you if you use it yourself, connects their own
          account afterward.
        </p>
      )}
    </form>
  )
}

export interface ToolCurationProps {
  tools: DiscoveredTool[]
  selected: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
}

export function ToolCuration({ tools, selected, onChange }: ToolCurationProps) {
  const toggle = (name: string, on: boolean) => {
    const next = new Set(selected)
    if (on) next.add(name)
    else next.delete(name)
    onChange(next)
  }
  return (
    <div className={STACK}>
      <div className="tw:flex tw:items-center tw:gap-3">
        <ButtonInline
          type="button"
          onClick={() => onChange(new Set(tools.filter((t) => t.readOnly).map((t) => t.name)))}
        >
          Read-only tools
        </ButtonInline>
        <ButtonInline type="button" onClick={() => onChange(new Set())}>
          None
        </ButtonInline>
        <span style={{ ...NOTE, marginLeft: 'auto' }}>
          {selected.size} of {tools.length} on
        </span>
      </div>
      <ul
        className="tw:flex tw:flex-col tw:gap-1"
        style={{ listStyle: 'none', margin: 0, padding: 0 }}
      >
        {tools.map((tool) => (
          <li key={tool.name}>
            <Checkbox
              checked={selected.has(tool.name)}
              onCheckedChange={(on) => toggle(tool.name, on)}
              description={
                tool.description ? (
                  <span style={TWO_LINES} title={tool.description}>
                    {tool.description}
                  </span>
                ) : undefined
              }
            >
              <span className="tw:flex tw:items-center tw:gap-2">
                {tool.name}
                {!tool.readOnly && <Badge color="amber">writes</Badge>}
              </span>
            </Checkbox>
          </li>
        ))}
      </ul>
    </div>
  )
}

export interface GrantStepProps {
  entry: CatalogEntry
  groups: Group[] | undefined
  isPending: boolean
  failed: boolean
  selected: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
}

export function GrantStep({
  entry,
  groups,
  isPending,
  failed,
  selected,
  onChange,
}: GrantStepProps) {
  if (isPending) return <StateView state="loading" message="Loading groups…" />
  if (failed) {
    return (
      <StateView
        state="failed"
        message="Couldn't load groups. You can give a group access from the source's page instead."
      />
    )
  }
  if (!groups || groups.length === 0) {
    return (
      <StateView
        state="empty"
        message="No groups exist yet. Create one on the Access page, then give it access from this source's page."
        action={
          <Button asChild variant="outline" size="small">
            <a href="/admin/access" target="_blank" rel="noopener noreferrer">
              Open Access
            </a>
          </Button>
        }
      />
    )
  }
  return (
    <fieldset className={STACK} style={{ border: 0, margin: 0, padding: 0 }}>
      <legend className="tw:sr-only">Groups that can use {entry.name}</legend>
      {groups.map((group) => (
        <Checkbox
          key={group.id}
          checked={selected.has(group.id)}
          onCheckedChange={(on) => {
            const next = new Set(selected)
            if (on) next.add(group.id)
            else next.delete(group.id)
            onChange(next)
          }}
        >
          {group.name}
        </Checkbox>
      ))}
    </fieldset>
  )
}

export function OAuthDone({ entry }: { entry: CatalogEntry }) {
  return (
    <div className={STACK}>
      <StepHeading
        entry={entry}
      >{`${entry.name} is registered and ready for the whole organization.`}</StepHeading>
      <p style={NOTE}>
        Nobody is connected yet. OAuth needs a real sign-in before its tools can be discovered.
        Connect your own account now to pick which tools are on and who can use them right away, or
        leave it for later: anyone can connect from <a href="/me/connections">My Connections</a>,
        and you finish tool selection and access from this source's page once someone has.
      </p>
    </div>
  )
}

export interface OAuthManualProps {
  entry: CatalogEntry
  detail: OAuthDiscoveryDetail
  onSave: (body: OAuthClientConfigRequest) => void
}

export function OAuthManual({ entry, detail, onSave }: OAuthManualProps) {
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [authz, setAuthz] = useState(detail.authorizationEndpoint)
  const [tokenUrl, setTokenUrl] = useState(detail.tokenEndpoint)
  const [issuer, setIssuer] = useState(detail.issuer)
  const [scopes, setScopes] = useState('')
  const found = detail.authorizationEndpoint !== ''
  const intro = found
    ? `${entry.name} is registered on the instance, but its authorization server doesn't support automatic client setup (${detail.message}). Its authorization and token endpoints were already found and are filled in below. Paste the client ID, and the secret if it has one, from an OAuth app you create there.`
    : `${entry.name} is registered on the instance, but its authorization server doesn't support automatic client setup (${detail.message}). Paste the client details from an OAuth app you create there instead.`

  return (
    <form
      id={OAUTH_MANUAL_FORM_ID}
      className={STACK}
      onSubmit={(event) => {
        event.preventDefault()
        const body: OAuthClientConfigRequest = {
          client_id: clientId.trim(),
          client_secret: clientSecret,
          authorization_endpoint: authz.trim(),
          token_endpoint: tokenUrl.trim(),
        }
        if (issuer.trim()) body.issuer = issuer.trim()
        if (scopes.trim()) body.scopes = scopes.trim()
        onSave(body)
      }}
    >
      <p style={NOTE}>{intro}</p>
      <Field id="oauth-client-id" label="Client ID">
        <TextInput
          id="oauth-client-id"
          value={clientId}
          autoComplete="off"
          onValueChange={setClientId}
        />
      </Field>
      <Field id="oauth-client-secret" label="Client secret">
        <PasswordInput
          id="oauth-client-secret"
          value={clientSecret}
          placeholder="Leave blank for a public client"
          onValueChange={setClientSecret}
        />
      </Field>
      <Field id="oauth-authz" label="Authorization endpoint">
        <TextInput
          id="oauth-authz"
          value={authz}
          placeholder="https://…"
          onValueChange={setAuthz}
        />
      </Field>
      <Field id="oauth-token" label="Token endpoint">
        <TextInput
          id="oauth-token"
          value={tokenUrl}
          placeholder="https://…"
          onValueChange={setTokenUrl}
        />
      </Field>
      <Field id="oauth-issuer" label="Issuer (optional)">
        <TextInput
          id="oauth-issuer"
          value={issuer}
          placeholder="Defaults to the authorization endpoint's origin"
          onValueChange={setIssuer}
        />
      </Field>
      <Field id="oauth-scopes" label="Scopes (optional)">
        <TextInput
          id="oauth-scopes"
          value={scopes}
          placeholder="read write"
          onValueChange={setScopes}
        />
      </Field>
    </form>
  )
}

function Field({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  )
}
