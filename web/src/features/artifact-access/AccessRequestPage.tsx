import { AppLink } from '../../patterns/AppLink'
import { setSubmitError, useAppForm } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { FactList, formatAbsolute, Note, Timestamp } from '../../patterns'
import { PageHeader } from '../../patterns/PageHeader'
import { SectionCard } from '../../patterns/SectionCard'
import { StateView } from '../../patterns/StateView'
import { artifactAccessApi, KEYS } from './api'

type AccessContext = components['schemas']['AccessRequestContext']

export function RequestContext({ context }: { context: AccessContext }) {
  const owner = context.owner_name ?? null
  const goesTo =
    context.recipient === 'admins'
      ? 'Instance administrators'
      : owner
        ? `${owner} (the owner)`
        : 'The artifact owner'
  return (
    <>
      <FactList
        label="About this artifact"
        facts={[
          { label: 'Owner', value: owner ?? 'Name unavailable' },
          { label: 'Your request goes to', value: goesTo },
          { label: 'Last updated', value: <Timestamp value={context.updated_at ?? null} /> },
        ]}
      />
      {context.recipient === 'admins' && (
        <Note tone="neutral">
          The owner cannot take requests, so administrators review it. They are not notified
          automatically.
        </Note>
      )}
    </>
  )
}

export const MESSAGE_MAX = 1000

export const navigation = { go: (url: string) => window.location.assign(url) }

const REDIRECT_WINDOW_MS = 60_000

export function claimReaderRedirect(
  email: string,
  share: string,
  now: number = Date.now(),
): boolean {
  const key = `artifact-access-redirect:${email.toLowerCase()}:${share}`
  try {
    const stored: unknown = JSON.parse(window.sessionStorage.getItem(key) ?? '[]')
    const recent = (Array.isArray(stored) ? stored : []).filter(
      (t): t is number => typeof t === 'number' && now - t < REDIRECT_WINDOW_MS,
    )
    if (recent.length > 0) return false
    window.sessionStorage.setItem(key, JSON.stringify([...recent, now]))
  } catch {
    return true
  }
  return true
}

export function requestedOn(iso: string): string {
  return formatAbsolute(iso, { dateOnly: true })
}

export function submitMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 422)
      return `Your message is too long. The limit is ${MESSAGE_MAX} characters.`
    if (error.status === 429)
      return 'You have sent too many access requests today. Try again tomorrow.'
    if (error.status === 409)
      return 'Your last request was declined recently. You can ask again in a few days.'
    if (error.status === 404) return 'This link can no longer be used to request access.'
  }
  return 'The request could not be sent. Try again.'
}

function RequestForm({
  share,
  api,
  onSent,
  recipient,
}: {
  share: string
  api: ApiClient
  onSent: () => Promise<unknown>
  recipient: AccessContext['recipient'] | null
}) {
  const form = useAppForm({
    defaultValues: { message: '' },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        await artifactAccessApi(api).request(share, value.message.trim())
        await onSent()
      } catch (error) {
        setSubmitError(formApi, submitMessage(error))
        if (error instanceof ApiError && error.status === 409) await onSent()
      }
    },
  })
  const formId = 'artifact-access-form'
  return (
    <form.AppForm>
      <form.FormBody id={formId} aria-label="Request access">
        <form.AppField name="message">
          {(field) => (
            <field.TextareaField
              label={
                recipient === 'admins'
                  ? 'Message to the administrators (optional)'
                  : 'Message to the owner (optional)'
              }
              maxLength={MESSAGE_MAX}
              help={
                <form.Subscribe selector={(state) => state.values.message.length}>
                  {(length) => (
                    <span>
                      {length} / {MESSAGE_MAX}
                    </span>
                  )}
                </form.Subscribe>
              }
            />
          )}
        </form.AppField>
        <p>
          Your name, email and message will be visible to the owner and instance administrators.
        </p>
        <form.SubmitErrorAlert />
        <div className="form-page__actions">
          <form.SubmitButton form={formId}>Request access</form.SubmitButton>
        </div>
      </form.FormBody>
    </form.AppForm>
  )
}

export interface AccessRequestPageProps {
  client: ApiClient
  share: string
  email: string
}

export function AccessRequestPage({ client, share, email }: AccessRequestPageProps) {
  const queryClient = useQueryClient()
  const key = KEYS.mine(share)
  const query = useQuery({
    queryKey: key,
    queryFn: () => artifactAccessApi(client).mine(share),
    enabled: share !== '',
    retry: false,
  })
  const readerUrl = query.data?.state === 'has_access' ? query.data.reader_url : null
  const [looped, setLooped] = useState(false)
  useEffect(() => {
    if (!readerUrl) return
    if (claimReaderRedirect(email, share)) navigation.go(readerUrl)
    else setLooped(true)
  }, [readerUrl, email, share])

  if (share === '' || (query.error instanceof ApiError && query.error.status === 404)) {
    return (
      <StateView
        state="not_found"
        size="page"
        titleAs="h1"
        title="Request access"
        message="This page could not be found."
      />
    )
  }
  if (query.isPending || (readerUrl && !looped)) {
    return <StateView state="loading" message="Loading…" />
  }
  if (query.isError || query.data.state === 'has_access') {
    return (
      <StateView
        state="failed"
        size="page"
        titleAs="h1"
        title="Request access"
        message="Could not load this page. Try again."
      />
    )
  }

  const data = query.data
  const context = data.context ?? null
  return (
    <div className="artifact-access">
      <PageHeader
        title="You need access to this artifact."
        subtitle={
          <>
            Signed in as {email}. <AppLink href="/auth/logout">Switch account</AppLink>
          </>
        }
      />
      <SectionCard id="request" title="Request access">
        {context && <RequestContext context={context} />}
        {data.state === 'pending' && (
          <p>Request sent{data.request ? ` on ${requestedOn(data.request.created_at)}` : ''}.</p>
        )}
        {data.state === 'declined' && <p>Your request was declined.</p>}
        {data.state === 'form' && (
          <RequestForm
            share={share}
            api={client}
            recipient={context?.recipient ?? null}
            onSent={() => queryClient.invalidateQueries({ queryKey: key })}
          />
        )}
      </SectionCard>
    </div>
  )
}
