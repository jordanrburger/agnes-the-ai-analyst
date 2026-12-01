import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, dayAndClock } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { LiveDataState } from '../artifact-viewer/liveData'
import {
  CONSENT_TEXT,
  preparedNumbersApi,
  preparedStateKey,
  type PreparedNumbersState,
} from './api'

const BUSY = ['checking', 'waiting', 'running', 'confirming']

export interface PreparedMark {
  facts: string[]
  action: { label: string; onSelect: () => void } | null
}

export function preparedFacts(
  state: PreparedNumbersState | null,
  tookSeconds: number | null,
): string[] {
  if (!state?.available) return []
  const facts: string[] = []
  if (state.consent && state.state === 'needs_reconsent')
    facts.push('This report changed. Keep your numbers ready?')
  else if (state.consent && state.prepared_at)
    facts.push(`Prepared for you ${dayAndClock(state.prepared_at)} · only you can see this`)
  if (state.consent && state.state === 'paused_signin')
    facts.push('Reconnect your sign-in to keep your numbers ready.')
  if (state.consent && state.state === 'paused_capacity')
    facts.push('Not prepared today: capacity.')
  const offerAfter = state.offer_after_s ?? null
  if (!state.consent && tookSeconds !== null && offerAfter !== null && tookSeconds > offerAfter)
    facts.push(`These numbers took ${tookSeconds} s. Keep them ready?`)
  return facts
}

export function usePreparedNumbers(
  api: ApiClient,
  artifactId: string,
  live: LiveDataState,
  switchOn: boolean,
  brand: string,
): { mark: PreparedMark | null; dialog: ReactNode } {
  const client = useMemo(() => preparedNumbersApi(api), [api])
  const queryClient = useQueryClient()
  const status = live.status
  const enabled = switchOn && status?.mode === 'viewer' && status.reader === 'self' && !status.held
  const key = preparedStateKey(artifactId)
  const state = useQuery({
    queryKey: key,
    queryFn: () => client.state(artifactId),
    enabled,
    retry: false,
  })
  const [asking, setAsking] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [tookSeconds, setTookSeconds] = useState<number | null>(null)
  const started = useRef<number | null>(null)

  useEffect(() => {
    if (BUSY.includes(live.refresh)) {
      if (started.current === null) started.current = Date.now()
      return
    }
    if (started.current === null) return
    const took = Date.now() - started.current
    started.current = null
    if (live.refresh === 'done') setTookSeconds(Math.round(took / 1000))
  }, [live.refresh])

  const keep = useMutation({
    mutationFn: () => client.on(artifactId),
    onSuccess: (next) => {
      queryClient.setQueryData(key, next)
      setAsking(false)
      toast.success('Your numbers will be kept ready')
    },
  })
  const stop = useMutation({
    mutationFn: () => client.off(artifactId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key })
      setStopping(false)
      toast.success('Stopped keeping your numbers ready')
    },
  })

  if (!enabled || !state.data?.available) return { mark: null, dialog: null }
  const current = state.data
  const on = current.consent && current.state !== 'needs_reconsent'
  const mark: PreparedMark = {
    facts: preparedFacts(current, tookSeconds),
    action: on
      ? { label: 'Stop keeping my numbers ready', onSelect: () => setStopping(true) }
      : { label: 'Keep my numbers ready', onSelect: () => setAsking(true) },
  }
  const dialog = (
    <>
      <ConfirmAction
        open={stopping}
        title="Stop keeping your numbers ready?"
        body="The numbers kept for you for this report are deleted at once and nothing is prepared in the morning."
        confirmLabel="Stop and delete"
        busyLabel="Switching off…"
        busy={stop.isPending}
        error={stop.isError ? humanError(stop.error) : undefined}
        onCancel={() => {
          stop.reset()
          setStopping(false)
        }}
        onConfirm={() => stop.mutate()}
      />
      <ConfirmAction
        open={asking}
        tone="primary"
        title="Keep your numbers ready?"
        body={`${brand} ${CONSENT_TEXT}`}
        confirmLabel="Keep my numbers ready"
        busyLabel="Switching on…"
        busy={keep.isPending}
        error={keep.isError ? humanError(keep.error) : undefined}
        onCancel={() => {
          keep.reset()
          setAsking(false)
        }}
        onConfirm={() => keep.mutate()}
      />
    </>
  )
  return { mark, dialog }
}
