import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import {
  CollapsibleList,
  ConfirmAction,
  Note,
  RowActions,
  LoadFailed,
  StateView,
  Timestamp,
  formatTimestamp,
} from '../../patterns'
import type { FormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import {
  PhoneRequestError,
  profileKeys,
  type MeProfileApi,
  type PhoneCall,
  type PhoneNumber,
  type Profile,
} from './api'

export function phoneMessage(error: unknown, brand: string): string {
  if (!(error instanceof PhoneRequestError)) return 'Something went wrong. Please try again.'
  const { code, attemptsLeft } = error.detail
  switch (code) {
    case 'invalid_phone_number':
      return 'Enter the number in international format, for example +420 600 000 000.'
    case 'number_taken':
      return `This number is already registered in ${brand}.`
    case 'enrolment_rate_limited':
      return 'You can request at most three verification calls a day.'
    case 'voice_not_configured':
    case 'voice_enrolment_not_configured':
      return 'Phone calls are not set up on this instance.'
    case 'enrolment_call_failed':
      return 'The verification call could not be placed. Try again later.'
    case 'wrong_code':
      return attemptsLeft == null
        ? 'That code is not right.'
        : `That code is not right. Attempts left: ${attemptsLeft}.`
    case 'challenge_burned':
      return 'Too many wrong codes. Request a new call.'
    case 'challenge_expired':
      return 'The code has expired. Request a new call.'
    default:
      return 'Something went wrong. Please try again.'
  }
}

const PIN_PATTERN = /^[0-9]{4,6}$/

function AddNumber({
  api,
  brand,
  onDone,
}: {
  api: MeProfileApi
  brand: string
  onDone: () => void
}) {
  const [number, setNumber] = useState('')
  const [code, setCode] = useState('')
  const [challenge, setChallenge] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const start = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => api.startEnrolment(number.trim()),
    onSuccess: (data) => {
      setError(null)
      setChallenge(data.challenge_id)
    },
    onError: (e) => setError(phoneMessage(e, brand)),
  })
  const verify = useMutation({
    mutationFn: (challengeId: string) => api.verifyEnrolment(challengeId, code.trim()),
    onSuccess: () => {
      setError(null)
      setChallenge(null)
      setNumber('')
      setCode('')
      toast.success('Number verified')
      onDone()
    },
    onError: (e) => {
      setError(phoneMessage(e, brand))
      if (
        e instanceof PhoneRequestError &&
        (e.detail.code === 'challenge_burned' || e.detail.code === 'challenge_expired')
      )
        setChallenge(null)
    },
  })
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {challenge ? (
        <FormGroup>
          <Label htmlFor="phone-code">The code you heard on the call</Label>
          <TextInput
            id="phone-code"
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            onValueChange={(value) => setCode(String(value))}
          />
        </FormGroup>
      ) : (
        <FormGroup>
          <Label htmlFor="phone-number">Add a number</Label>
          <TextInput
            id="phone-number"
            inputMode="tel"
            placeholder="+420 600 000 000"
            value={number}
            onValueChange={(value) => setNumber(String(value))}
          />
        </FormGroup>
      )}
      {error ? <Note tone="warn">{error}</Note> : null}
      {challenge ? (
        <Button
          variant="secondary"
          className="tw:self-start"
          disabled={verify.isPending}
          disabledReason={code.trim() ? undefined : 'Enter the code.'}
          onClick={() => verify.mutate(challenge)}
        >
          {verify.isPending ? 'Confirming…' : 'Confirm'}
        </Button>
      ) : (
        <Button
          variant="secondary"
          className="tw:self-start"
          disabled={start.isPending}
          disabledReason={number.trim() ? undefined : 'Enter your phone number.'}
          onClick={() => start.mutate()}
        >
          {start.isPending ? 'Calling…' : 'Verify by call'}
        </Button>
      )}
    </div>
  )
}

function callSummary(call: PhoneCall): string {
  const who = `${call.agent_name || 'Agent'} · ${call.caller_number ?? 'unknown number'}`
  const when = formatTimestamp(call.started_at)
  return `${who} — ${when}${call.reported_at ? ' · reported' : ''}`
}

export function usePhoneQueries(api: MeProfileApi, enabled: boolean) {
  const numbers = useQuery({
    queryKey: profileKeys.phoneNumbers,
    queryFn: api.phoneNumbers,
    enabled,
  })
  const calls = useQuery({ queryKey: profileKeys.phoneCalls, queryFn: api.phoneCalls, enabled })
  const pin = useQuery({ queryKey: profileKeys.phonePin, queryFn: api.phonePin, enabled })
  return { numbers, calls, pin }
}

export type PhoneQueries = ReturnType<typeof usePhoneQueries>

export function phoneMeta(queries: PhoneQueries): string | undefined {
  const count = queries.numbers.data?.length
  if (count == null) return undefined
  return count ? `${count} verified` : 'None'
}

function QueryPart<T>({
  query,
  what,
  children,
}: {
  query: UseQueryResult<T>
  what: string
  children: (data: T) => ReactNode
}) {
  if (query.isPending) return <StateView state="loading" message={`Loading ${what}…`} />
  if (query.isError) return <LoadFailed what={what} query={query} />
  return <>{children(query.data)}</>
}

type Pending =
  | { kind: 'number'; item: PhoneNumber }
  | { kind: 'call'; item: PhoneCall }
  | { kind: 'pin' }
  | null

export function PhoneBody({
  api,
  brand,
  profile,
  queries,
  form,
}: {
  api: MeProfileApi
  brand: string
  profile: Profile
  queries: PhoneQueries
  form: FormSections
}) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<Pending>(null)
  const refresh = (key: readonly string[]) => queryClient.invalidateQueries({ queryKey: key })
  const confirm = useMutation({
    mutationFn: async (target: NonNullable<Pending>) => {
      if (target.kind === 'number') await api.removeNumber(target.item.id)
      else if (target.kind === 'call') await api.reportCall(target.item.id)
      else await api.removePin()
      return target
    },
    onSuccess: async (target) => {
      setPending(null)
      if (target.kind === 'number') {
        toast.success('Number removed')
        await refresh(profileKeys.phoneNumbers)
      } else if (target.kind === 'call') {
        toast.success('Call reported')
        await refresh(profileKeys.phoneCalls)
      } else {
        toast.success('PIN removed')
        await refresh(profileKeys.phonePin)
      }
    },
    onError: (_e, target) =>
      toast.error(
        target.kind === 'pin'
          ? 'The PIN could not be removed. Please try again.'
          : 'Something went wrong. Please try again.',
      ),
  })
  const { numbers, calls, pin } = queries
  const pinText = (pinState: NonNullable<typeof pin.data>) =>
    !pinState.is_set
      ? 'No PIN set. Agents their owners protect with a PIN refuse your phone calls until you set one.'
      : pinState.locked
        ? 'Locked after too many wrong PINs. Set a new PIN to call PIN-protected agents again.'
        : 'PIN set. Type it, then #, when a PIN-protected agent asks for it.'
  const confirmText =
    pending?.kind === 'number'
      ? {
          title: `Remove ${pending.item.e164}?`,
          body: 'Calls from it will no longer reach agents.',
          label: 'Remove number',
          busy: 'Removing…',
        }
      : pending?.kind === 'call'
        ? {
            title: 'Report this call?',
            body: 'Its transcript and chat session will be deleted.',
            label: 'Report call',
            busy: 'Reporting…',
          }
        : {
            title: 'Remove your phone PIN?',
            body: 'PIN-protected agents will refuse your phone calls.',
            label: 'Remove PIN',
            busy: 'Removing…',
          }
  return (
    <div>
      <h3>Verified numbers</h3>
      <QueryPart query={numbers} what="your verified numbers">
        {(list) =>
          list.length === 0 ? (
            <StateView state="empty" message="No verified numbers yet." />
          ) : (
            <CollapsibleList
              search={{ text: (item) => item.words, noun: { one: 'number', other: 'numbers' } }}
              label="Verified numbers"
              items={list.map((n) => ({
                id: n.id,
                words: [n.e164],
                summary: (
                  <span className="tw:flex tw:items-center tw:justify-between tw:gap-3">
                    <span>
                      <strong>{n.e164}</strong> — Verified{' '}
                      <Timestamp value={n.verified_at} dateOnly />
                    </span>
                    <RowActions
                      actions={[
                        {
                          label: 'Remove',
                          tone: 'danger',
                          onClick: () => setPending({ kind: 'number', item: n }),
                        },
                      ]}
                    />
                  </span>
                ),
              }))}
            />
          )
        }
      </QueryPart>
      <AddNumber api={api} brand={brand} onDone={() => void refresh(profileKeys.phoneNumbers)} />
      <h3>Recent calls</h3>
      <QueryPart query={calls} what="your recent calls">
        {(list) =>
          list.length === 0 ? (
            <StateView state="empty" message="No phone calls yet." />
          ) : (
            <CollapsibleList
              search={{
                debt: 'The endpoint returns only the 20 most recent calls and has no search over older ones.',
              }}
              label="Recent calls"
              items={list.map((c) => ({
                id: c.id,
                summary: (
                  <span className="tw:flex tw:items-center tw:justify-between tw:gap-3">
                    <span>{callSummary(c)}</span>
                    {c.reported_at ? null : (
                      <RowActions
                        actions={[
                          {
                            label: 'I did not make this call',
                            tone: 'danger',
                            onClick: () => setPending({ kind: 'call', item: c }),
                          },
                        ]}
                      />
                    )}
                  </span>
                ),
              }))}
            />
          )
        }
      </QueryPart>
      {form.body(
        {
          id: 'phone-language',
          title: 'Call language',
          fields: [
            {
              kind: 'select',
              name: 'language',
              label: 'Language agents speak on calls',
              options: [
                { value: '', label: 'Not set' },
                { value: 'cs', label: 'Czech' },
                { value: 'en', label: 'English' },
              ],
            },
          ],
          values: { language: profile.preferred_language ?? '' },
          submitLabel: 'Save',
          onSubmit: async (values) => {
            const value = values.language
            await api.setLanguage(value === 'cs' || value === 'en' ? value : null)
            await refresh(profileKeys.profile)
            toast.success('Language saved')
          },
        },
        profile.preferred_language ?? '',
      )}
      <QueryPart query={pin} what="your phone PIN">
        {(pinState) => (
          <>
            {form.body(
              {
                id: 'phone-pin',
                title: 'Phone PIN',
                intro: <p>{pinText(pinState)}</p>,
                fields: [
                  {
                    kind: 'secret',
                    name: 'pin',
                    label: 'New PIN',
                    state: pinState.is_set ? 'set' : 'unset',
                    help: '4 to 6 digits.',
                  },
                ],
                values: { pin: '' },
                submitLabel: pinState.is_set ? 'Change PIN' : 'Set PIN',
                onSubmit: async (values) => {
                  const value = typeof values.pin === 'string' ? values.pin.trim() : ''
                  if (!PIN_PATTERN.test(value)) throw new Error('A PIN is 4 to 6 digits.')
                  try {
                    await api.setPin(value)
                  } catch {
                    throw new Error('The PIN could not be saved. Please try again.')
                  }
                  toast.success('PIN saved')
                  await refresh(profileKeys.phonePin)
                },
              },
              `${pinState.is_set}:${pinState.updated_at ?? ''}`,
            )}
            {pinState.is_set ? (
              <Button variant="danger" onClick={() => setPending({ kind: 'pin' })}>
                Remove PIN
              </Button>
            ) : null}
          </>
        )}
      </QueryPart>
      <ConfirmAction
        open={pending !== null}
        title={confirmText.title}
        body={confirmText.body}
        confirmLabel={confirmText.label}
        busyLabel={confirmText.busy}
        busy={confirm.isPending}
        tone="danger"
        onCancel={() => setPending(null)}
        onConfirm={() => pending && confirm.mutate(pending)}
      />
    </div>
  )
}
