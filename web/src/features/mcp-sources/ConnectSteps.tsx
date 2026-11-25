import { AppLink } from '../../patterns/AppLink'
import { hostedIn } from '../../patterns/leaveGuard'
import {
  Alert,
  Button,
  Checkbox,
  FormGroup,
  Label,
  PasswordInput,
  Switch,
  TextInput,
} from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { CopyValue, ListSearch, LongList, StateView, matchesAllTerms } from '../../patterns'
import { McpIcon } from './McpIcon'
import { endpointParams, paramErrors, resolveEndpoint } from './catalog'
import { TUNING_HINT } from './connectCopy'
import type { CatalogEntry, Group, OAuthClientConfigRequest, OAuthDiscoveryDetail } from './types'

hostedIn('SidePanel')

const STACK = 'tw:flex tw:flex-col tw:gap-3'
const NOTE = { color: 'var(--ds-text-secondary)', fontSize: 13, margin: 0 } as const

export const CONNECT_FORM_ID = 'connect-form'
export const OAUTH_MANUAL_FORM_ID = 'oauth-manual-form'

function hostOf(url: string): string {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

export function StepHeading({ entry, children }: { entry: CatalogEntry; children?: string }) {
  return (
    <div className="tw:flex tw:items-center tw:gap-3">
      <McpIcon slug={entry.slug} hasIcon={entry.has_icon} name={entry.name} size={40} />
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
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (message) ref.current?.scrollIntoView?.({ block: 'nearest' })
  }, [message])
  if (!message) return null
  return (
    <div ref={ref}>
      <Alert
        variant="error"
        hideIcon
        role="alert"
        actions={
          link ? (
            <Button asChild variant="secondary" size="small">
              <AppLink href={link.href} external>
                {link.label}
              </AppLink>
            </Button>
          ) : undefined
        }
      >
        {message}
      </Alert>
    </div>
  )
}

export function LeavingNotice({ name }: { name: string }) {
  return (
    <Alert variant="warning" hideIcon role="alert">
      {`Remove ${name}? Its setup is incomplete, so closing now deletes it and anything you typed here.`}
    </Alert>
  )
}

export interface ConnectFormProps {
  entry: CatalogEntry
  brand: string
  onSubmit: (token: string, params: Record<string, string>) => void
}

export function ConnectForm({ entry, brand, onSubmit }: ConnectFormProps) {
  const [token, setToken] = useState('')
  const [params, setParams] = useState<Record<string, string>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const fields = endpointParams(entry)
  return (
    <form
      id={CONNECT_FORM_ID}
      className={STACK}
      onSubmit={(event) => {
        event.preventDefault()
        const found = paramErrors(entry, params)
        setErrors(found)
        if (Object.keys(found).length === 0) onSubmit(token, params)
      }}
    >
      <StepHeading entry={entry} />
      <p style={NOTE}>
        {hostOf(resolveEndpoint(entry, params))} ·{' '}
        <AppLink href={entry.docs_url} external>
          {entry.name} docs
        </AppLink>
      </p>
      {fields.map((param, index) => (
        <FormGroup key={param.key} state={errors[param.key] ? 'error' : 'default'}>
          <Label htmlFor={`connect-param-${param.key}`}>{param.label}</Label>
          <TextInput
            id={`connect-param-${param.key}`}
            value={params[param.key] ?? ''}
            placeholder={param.placeholder ?? undefined}
            autoComplete="off"
            autoFocus={index === 0}
            aria-invalid={errors[param.key] ? true : undefined}
            onValueChange={(value) => {
              setParams((current) => ({ ...current, [param.key]: value }))
              setErrors((current) => {
                const next = { ...current }
                delete next[param.key]
                return next
              })
            }}
          />
          {param.help && <p style={NOTE}>{param.help}</p>}
          {errors[param.key] && <FormGroup.Error role="alert">{errors[param.key]}</FormGroup.Error>}
        </FormGroup>
      ))}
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
            autoFocus={fields.length === 0}
            allowPasswordToggle
            passwordToggleLabel="API token"
            onValueChange={setToken}
          />
          <p style={NOTE}>
            Stored encrypted in {brand}'s credential vault and shared by everyone using this
            connection. The {entry.name} docs say where to generate one.
          </p>
        </div>
      )}
      {entry.auth_type === 'oauth' && (
        <p style={NOTE}>
          {brand} registers itself as an app with {entry.name}, so each person can sign in with
          their own account. An OAuth token belongs to a person, so nobody is connected yet. Each
          analyst, including you if you use it yourself, connects their own account afterward.
        </p>
      )}
    </form>
  )
}

export interface EnableStepProps {
  entry: CatalogEntry
  groups: Group[] | undefined
  isPending: boolean
  failed: boolean
  selected: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
  allowWrites: boolean
  onAllowWritesChange: (on: boolean) => void
}

const GROUPS = { one: 'group', other: 'groups' }

export function EnableStep({
  entry,
  groups,
  isPending,
  failed,
  selected,
  onChange,
  allowWrites,
  onAllowWritesChange,
}: EnableStepProps) {
  const [term, setTerm] = useState('')
  if (isPending) return <StateView state="loading" message="Loading groups…" />
  if (failed) {
    return (
      <StateView
        state="failed"
        message="Couldn't load groups. You can enable it from the source's page instead."
      />
    )
  }
  if (!groups || groups.length === 0) {
    return (
      <StateView
        state="empty"
        message="No groups exist yet. Create one on the Access page, then enable this source from its page."
        action={
          <Button asChild variant="secondary" size="small">
            <AppLink href="/admin/access" external>
              Open Access
            </AppLink>
          </Button>
        }
      />
    )
  }
  return (
    <div className={STACK}>
      <StepHeading entry={entry}>{`Who gets ${entry.name}?`}</StepHeading>
      <ListSearch count={groups.length} noun={GROUPS} value={term} onChange={setTerm} />
      <fieldset className={STACK} style={{ border: 0, margin: 0, padding: 0 }}>
        <legend className="tw:sr-only">Groups that get {entry.name}</legend>
        <LongList
          rows={groups}
          term={term}
          noun={GROUPS}
          matches={(group, t) =>
            matchesAllTerms(`${group.display_name || group.name} ${group.name}`, t)
          }
        >
          {(visible, listState) =>
            listState === 'nothing_found' ? (
              <StateView state="empty" message="No group matches that." />
            ) : (
              visible.map((group) => (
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
                  {group.display_name || group.name}
                </Checkbox>
              ))
            )
          }
        </LongList>
      </fieldset>
      <div className="tw:flex tw:items-start tw:gap-3">
        <Switch
          id="enable-allow-writes"
          checked={allowWrites}
          aria-describedby="enable-allow-writes-help"
          onCheckedChange={(on) => onAllowWritesChange(on === true)}
        />
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor="enable-allow-writes">Allow write tools</Label>
          <p id="enable-allow-writes-help" style={NOTE}>
            Off by default: people get the tools that only read. Turn on to include tools that
            create, change or delete data in {entry.name}.
          </p>
        </div>
      </div>
      <p style={NOTE}>{TUNING_HINT}</p>
    </div>
  )
}

export function ResultStep({
  entry,
  lines,
  signInRedirectUri,
}: {
  entry: CatalogEntry
  lines: string[]
  signInRedirectUri: string | null
}) {
  return (
    <div className={STACK}>
      <StepHeading entry={entry}>{lines[0] ?? ''}</StepHeading>
      {lines.slice(1).map((line, i) => (
        <p key={`${i}:${line}`} style={NOTE}>
          {line}
        </p>
      ))}
      {signInRedirectUri && <RedirectWarning entry={entry} signInRedirectUri={signInRedirectUri} />}
    </div>
  )
}

export function RedirectWarning({
  entry,
  signInRedirectUri,
}: {
  entry: CatalogEntry
  signInRedirectUri: string
}) {
  return (
    <Alert variant="warning">
      <div className={STACK}>
        <span>
          {`People sign in to ${entry.name} with this instance's Google sign-in app. Before anyone connects, add this URL to that app's authorized redirect URIs in Google Cloud, and enable the ${entry.name} MCP API in the same project.`}{' '}
          <AppLink href={entry.docs_url} external>
            {entry.name} docs
          </AppLink>
        </span>
        <CopyValue label="Redirect URL to add" value={signInRedirectUri} />
      </div>
    </Alert>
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
  const [scopes, setScopes] = useState(detail.scopes)
  const found = detail.authorizationEndpoint !== ''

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
      <p style={NOTE}>
        {`${entry.name} doesn't let apps register themselves (${detail.message}). Create an app in ${entry.name} yourself, then paste its client details here.`}{' '}
        <AppLink href={entry.docs_url} external>
          {entry.name} docs
        </AppLink>
      </p>
      {detail.redirectUri && (
        <CopyValue label="Redirect URL to give the app" value={detail.redirectUri} />
      )}
      {found && (
        <p style={NOTE}>The authorization and token endpoints were found and are filled in.</p>
      )}
      <Field id="oauth-client-id" label="Client ID">
        <TextInput
          id="oauth-client-id"
          value={clientId}
          autoComplete="off"
          autoFocus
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
