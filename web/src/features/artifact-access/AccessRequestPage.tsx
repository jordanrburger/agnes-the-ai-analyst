import { AppLink } from '../../patterns/AppLink'
import { Button, setSubmitError, useAppForm } from '@keboola/design'
import { Lock } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { FactList, PersonAvatar, Timestamp, ViewerPage, type Fact } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { stateAction } from '../../patterns/IndexBody'
import { loadFailureReason } from '../../api/errorMessages'
import { artifactAccessApi, KEYS } from './api'
import { CUT_LINK_HINT } from './cutLink'

type AccessContext = components['schemas']['AccessRequestContext']
type Mine = components['schemas']['AccessRequestMine']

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
                  ? 'Message to your admins (optional)'
                  : 'Message to the owner (optional)'
              }
              minRows={3}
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
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Your name, email and message will be visible to the owner and your admins.
        </p>
        <form.SubmitErrorAlert />
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <form.SubmitButton form={formId}>Request access</form.SubmitButton>
        </div>
      </form.FormBody>
    </form.AppForm>
  )
}

const ARTIFACTS_HREF = '/artifacts'

function BackToArtifacts() {
  return (
    <Button asChild variant="secondary">
      <AppLink href={ARTIFACTS_HREF}>Back to Artifacts</AppLink>
    </Button>
  )
}

function who(context: AccessContext | null): string {
  if (context?.recipient === 'admins') return 'Your admins'
  return context?.owner_name ?? 'The owner'
}

function Recipient({ context }: { context: AccessContext | null }) {
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-2">
      {context?.recipient === 'owner' && context.owner_name && (
        <PersonAvatar aria-hidden user={{ name: context.owner_name }} size={20} />
      )}
      {context?.recipient === 'owner' && context.owner_name
        ? `${context.owner_name}, the owner`
        : who(context)}
    </span>
  )
}

function RequestCard({ facts }: { facts: Fact[] }) {
  return (
    <div className="tw:bg-muted tw:px-4 tw:py-3" style={{ borderRadius: 'var(--ds-radius-card)' }}>
      <FactList label="Your request" facts={facts} />
    </div>
  )
}

function Gate({
  title,
  lead,
  children,
}: {
  title: ReactNode
  lead: ReactNode
  children: ReactNode
}) {
  return (
    <div className="tw:overflow-y-auto">
      <div className="tw:mx-auto tw:grid tw:max-w-xl tw:gap-4 tw:px-6 tw:py-16">
        <span className="tw:flex tw:size-12 tw:items-center tw:justify-center tw:rounded-xl tw:bg-muted tw:text-muted-foreground">
          <Lock aria-hidden size={20} />
        </span>
        <h2 className="tw:m-0 tw:text-2xl tw:leading-8 tw:font-semibold tw:text-foreground">
          {title}
        </h2>
        <p className="tw:m-0 tw:text-muted-foreground">{lead}</p>
        {children}
      </div>
    </div>
  )
}

function AccessGate({
  data,
  context,
  share,
  client,
  email,
  brand,
  onSent,
}: {
  data: Mine
  context: AccessContext | null
  share: string
  client: ApiClient
  email: string
  brand: string
  onSent: () => Promise<unknown>
}) {
  const signedIn = (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      Signed in as {email}. <AppLink href="/auth/logout">Switch account</AppLink>
    </p>
  )
  const nextStep = `${who(context)} gets your request. You’ll hear back in Inbox.`
  const goesTo: Fact = { label: 'Goes to', value: <Recipient context={context} /> }
  if (data.state === 'pending')
    return (
      <Gate title="Request sent" lead={nextStep}>
        <RequestCard
          facts={[
            ...(data.request
              ? [{ label: 'Sent', value: <Timestamp value={data.request.created_at} /> }]
              : []),
            goesTo,
          ]}
        />
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <BackToArtifacts />
        </div>
        {signedIn}
      </Gate>
    )
  if (data.state === 'declined')
    return (
      <Gate title="Your request was declined" lead="You can ask again in a few days.">
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <BackToArtifacts />
        </div>
        {signedIn}
      </Gate>
    )
  return (
    <Gate title="You need access to this artifact" lead={nextStep}>
      <RequestCard
        facts={[
          { label: 'Access', value: 'Reader' },
          goesTo,
          ...(context?.updated_at
            ? [{ label: 'Last updated', value: <Timestamp value={context.updated_at} /> }]
            : []),
        ]}
      />
      {context && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {context.recipient === 'admins'
            ? `The owner can’t take requests, so ${brand} sends it to your admins instead.`
            : `If the owner has left, ${brand} sends it to your admins instead.`}
        </p>
      )}
      <RequestForm
        share={share}
        api={client}
        recipient={context?.recipient ?? null}
        onSent={onSent}
      />
      {signedIn}
    </Gate>
  )
}

export interface AccessRequestPageProps {
  client: ApiClient
  share: string
  email: string
  brand: string
}

export function AccessRequestPage({ client, share, email, brand }: AccessRequestPageProps) {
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
        message={
          share === ''
            ? 'This page could not be found.'
            : `This page could not be found. ${CUT_LINK_HINT}`
        }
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
        message={`Couldn't load this page. ${loadFailureReason(query.error)}`}
        action={stateAction('failed', undefined, undefined, () => void query.refetch())}
      />
    )
  }

  const data = query.data
  const context = data.context ?? null
  const onSent = () => queryClient.invalidateQueries({ queryKey: key })
  return (
    <ViewerPage
      query={{ data, isPending: false, isError: false }}
      bar={() => ({
        back: { href: ARTIFACTS_HREF, label: 'Back to Artifacts' },
        lead: <Lock aria-hidden size={16} />,
        title: 'Request access',
      })}
      canvas={() => (
        <AccessGate
          data={data}
          context={context}
          share={share}
          client={client}
          email={email}
          brand={brand}
          onSent={onSent}
        />
      )}
      panel={null}
      onPanelChange={() => undefined}
      loading="Loading…"
      notFound={null}
    />
  )
}
