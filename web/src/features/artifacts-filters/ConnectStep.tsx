import { Button, ButtonInline, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { apiErrorCode, placeErrors, type PlacedErrors } from '../../api/errorMessages'
import { Note, SignInStatus, type NoteItem } from '../../patterns'
import { FailedState } from './FailedState'
import { SectionCard } from '../../patterns/SectionCard'
import type { SignInState } from '../../patterns/statusWords'
import {
  KNOWLEDGE_IMPORT_KEY,
  LANDING_MESSAGES,
  importErrorMessage,
  type KnowledgeImportRow,
  type KnowledgeImportSetup,
  type knowledgeImportApi,
} from './knowledgeImportApi'

type Api = ReturnType<typeof knowledgeImportApi>

function fieldMessage(placed: PlacedErrors, error: unknown, field: string): string | undefined {
  const message = placed.at(field)
  return message && apiErrorCode(error) ? importErrorMessage(error) : message
}

function setupNotes(setup: KnowledgeImportSetup): NoteItem[] {
  const notes: NoteItem[] = []
  if (!setup.allowed_site_set) {
    notes.push({
      id: 'allowed-site',
      tone: 'warn',
      title: 'No Confluence site is allowed yet',
      detail:
        'An admin sets the allowed Confluence site in Instance settings under Integrations. Until then no connection is accepted.',
    })
  }
  if (!setup.public_url_set) {
    notes.push({
      id: 'public-url',
      tone: 'warn',
      title: 'The public URL is not set',
      detail: 'Atlassian needs it to send you back. The API token path still works.',
    })
  }
  if (!setup.client_id_set) {
    notes.push({
      id: 'client-id',
      tone: 'neutral',
      title: 'No OAuth client id is set',
      detail:
        'Set the Confluence OAuth client id in Instance settings under Integrations to connect with Atlassian. The API token path still works.',
    })
  }
  if (!setup.client_secret_set) {
    notes.push({
      id: 'client-secret',
      tone: 'neutral',
      title: 'No OAuth client secret is stored',
      detail: 'Save it under OAuth client secret below to connect with Atlassian.',
    })
  }
  return notes
}

export function signInState(row: KnowledgeImportRow | undefined): SignInState {
  if (!row || row.state === 'connecting') return 'needed'
  return row.state === 'needs_reconnect' ? 'expired' : 'connected'
}

function describe(row: KnowledgeImportRow): string {
  const site = row.site_url ?? 'Confluence'
  const who = row.connected_account ? ` as ${row.connected_account}` : ''
  const how = row.auth_kind === 'token' ? 'with an API token' : 'with OAuth'
  return `${site}${who} ${how}.`
}

export interface ConnectStepProps {
  api: Api
  setup: KnowledgeImportSetup
  open: KnowledgeImportRow | undefined
  outcome?: string | null
  endImport: React.ReactNode
}

export function ConnectStep({ api, setup, open, outcome, endImport }: ConnectStepProps) {
  const queryClient = useQueryClient()
  const [site, setSite] = useState('')
  const [email, setEmail] = useState('')
  const [apiToken, setApiToken] = useState('')
  const [secret, setSecret] = useState('')
  const [secretForm, setSecretForm] = useState(false)
  const refresh = () => queryClient.invalidateQueries({ queryKey: KNOWLEDGE_IMPORT_KEY })

  const start = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: () => api.start(),
    onSuccess: (data) => window.location.assign(data.authorize_url),
  })
  const connectToken = useMutation({
    meta: { errorShownInline: true, success: 'Confluence is connected.' },
    mutationFn: () => api.connectToken({ site: siteValue, email, api_token: apiToken }),
    onSuccess: () => {
      setApiToken('')
      void refresh()
    },
  })
  const saveSecret = useMutation({
    meta: { errorShownInline: true, success: 'The client secret is saved.' },
    mutationFn: () => api.setClientSecret(secret),
    onSuccess: () => {
      setSecret('')
      setSecretForm(false)
      void refresh()
    },
  })

  const connected = signInState(open) === 'connected'
  const tokenErrors = placeErrors(connectToken.error, {
    site: ['site_invalid', 'site_not_allowed'],
    email: ['email_invalid'],
    api_token: ['token_invalid', 'credentials_rejected'],
  })
  const secretErrors = placeErrors(saveSecret.error, { secret: ['empty_secret'] })
  const messages = Array.from(
    new Set([
      ...(start.error ? [importErrorMessage(start.error)] : []),
      ...(connectToken.error && tokenErrors.rest ? [importErrorMessage(connectToken.error)] : []),
      ...(saveSecret.error && secretErrors.rest ? [importErrorMessage(saveSecret.error)] : []),
    ]),
  )
  const landing = outcome ? (LANDING_MESSAGES[outcome] ?? null) : null
  const notes = setupNotes(setup)
  const siteValue = site || (setup.allowed_site ? `https://${setup.allowed_site}` : '')
  const oauthReady =
    setup.allowed_site_set && setup.client_id_set && setup.client_secret_set && setup.public_url_set

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {landing && <Note tone={outcome === 'connected' ? 'neutral' : 'warn'}>{landing}</Note>}
      {notes.length > 0 && <Note items={notes} />}
      <div className="tw:flex tw:items-center tw:gap-2">
        <SignInStatus state={signInState(open)} />
        <span className="tw:text-sm">
          {connected && open ? describe(open) : 'Confluence is not connected.'}
        </span>
      </div>
      <div>
        <Button
          type="button"
          variant="primary"
          disabled={!oauthReady || start.isPending}
          disabledReason={oauthReady ? undefined : 'OAuth is not set up yet; see the notes above.'}
          onClick={() => start.mutate()}
        >
          {open && open.state !== 'connecting'
            ? 'Reconnect with Atlassian'
            : 'Connect with Atlassian'}
        </Button>
      </div>

      <SectionCard id="ki-token-form" title="Use an API token instead" collapsible="closed">
        <div className="tw:flex tw:flex-col tw:gap-4">
          <FormGroup
            state={fieldMessage(tokenErrors, connectToken.error, 'site') ? 'error' : 'default'}
          >
            <Label htmlFor="ki-site">Site</Label>
            <TextInput
              id="ki-site"
              value={siteValue}
              onValueChange={setSite}
              placeholder="https://name.atlassian.net"
              autoComplete="off"
              spellCheck={false}
            />
            {fieldMessage(tokenErrors, connectToken.error, 'site') && (
              <FormGroup.Error>
                {fieldMessage(tokenErrors, connectToken.error, 'site')}
              </FormGroup.Error>
            )}
          </FormGroup>
          <FormGroup
            state={fieldMessage(tokenErrors, connectToken.error, 'email') ? 'error' : 'default'}
          >
            <Label htmlFor="ki-email">Atlassian account email</Label>
            <TextInput
              id="ki-email"
              type="email"
              value={email}
              onValueChange={setEmail}
              autoComplete="off"
            />
            {fieldMessage(tokenErrors, connectToken.error, 'email') && (
              <FormGroup.Error>
                {fieldMessage(tokenErrors, connectToken.error, 'email')}
              </FormGroup.Error>
            )}
          </FormGroup>
          <FormGroup
            state={fieldMessage(tokenErrors, connectToken.error, 'api_token') ? 'error' : 'default'}
          >
            <Label htmlFor="ki-token">API token</Label>
            <TextInput
              id="ki-token"
              type="password"
              value={apiToken}
              onValueChange={setApiToken}
              autoComplete="off"
              spellCheck={false}
            />
            {fieldMessage(tokenErrors, connectToken.error, 'api_token') && (
              <FormGroup.Error>
                {fieldMessage(tokenErrors, connectToken.error, 'api_token')}
              </FormGroup.Error>
            )}
            <FormGroup.Help>
              An unscoped API token read through Basic authentication. Use OAuth where you can.
            </FormGroup.Help>
          </FormGroup>
          <div>
            <Button
              type="button"
              variant="secondary"
              disabled={
                !setup.allowed_site_set || !email.trim() || !apiToken || connectToken.isPending
              }
              disabledReason={
                !setup.allowed_site_set
                  ? 'No Confluence site is allowed yet.'
                  : !email.trim()
                    ? 'Enter the Atlassian account email.'
                    : !apiToken
                      ? 'Enter the API token.'
                      : undefined
              }
              onClick={() => connectToken.mutate()}
            >
              Connect with API token
            </Button>
          </div>
        </div>
      </SectionCard>

      <div>
        <ButtonInline type="button" onClick={() => setSecretForm((v) => !v)}>
          OAuth client secret
        </ButtonInline>
      </div>
      {secretForm && (
        <FormGroup
          state={fieldMessage(secretErrors, saveSecret.error, 'secret') ? 'error' : 'default'}
        >
          <Label htmlFor="ki-secret">Client secret</Label>
          <TextInput
            id="ki-secret"
            type="password"
            value={secret}
            onValueChange={setSecret}
            placeholder={setup.client_secret_set ? 'Stored. Type to replace it.' : undefined}
            autoComplete="off"
            spellCheck={false}
          />
          {fieldMessage(secretErrors, saveSecret.error, 'secret') && (
            <FormGroup.Error>
              {fieldMessage(secretErrors, saveSecret.error, 'secret')}
            </FormGroup.Error>
          )}
          <FormGroup.Help>
            Stored write-only in the server vault; it is never shown again.
          </FormGroup.Help>
          <div>
            <Button
              type="button"
              variant="secondary"
              disabled={!secret.trim() || saveSecret.isPending}
              disabledReason={secret.trim() ? undefined : 'Enter the client secret.'}
              onClick={() => saveSecret.mutate()}
            >
              Save secret
            </Button>
          </div>
        </FormGroup>
      )}

      {messages.map((message) => (
        <FailedState
          key={message}
          message={message}
          onRetry={() => {
            if (start.isError) start.mutate()
            else if (connectToken.isError) connectToken.mutate()
            else saveSecret.mutate()
          }}
        />
      ))}
      {endImport}
    </div>
  )
}
