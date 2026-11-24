import { useCallback, useEffect, useRef, useState } from 'react'
import { AudioLines, CheckIcon, Pause, Play, Square, Volume2 } from 'lucide-react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError, errorCode, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { IconButton } from '../../patterns/IconButton'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import { toast } from '../../patterns/toast'

type Plan = components['schemas']['ArtifactReadAloudPlan']
export type ReadAloudState = 'idle' | 'preparing' | 'playing' | 'paused'

const SILENCE =
  'data:audio/wav;base64,UklGRnQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YVAAAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgA=='
const POLL_MS = 2000
const POLL_LIMIT = 900
const RATES = [0.75, 1, 1.25, 1.5, 2] as const
const RATE_KEY = 'agnes.readAloud.rate'
const VOICE_KEY = 'agnes.readAloud.voice.'
const PREPARING_REASON = 'Preparing the audio. The first part plays as soon as it is ready.'

function stored(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function store(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    return
  }
}

function storedRate(): number {
  const value = Number(stored(RATE_KEY))
  return RATES.includes(value as (typeof RATES)[number]) ? value : 1
}

function readAloudError(err: unknown): string {
  if (err instanceof DOMException && (err.name === 'NotAllowedError' || err.name === 'AbortError'))
    return 'Your browser stopped the audio. Choose Read aloud again.'
  if (err instanceof DOMException && err.name === 'NotSupportedError')
    return 'Your browser cannot play this audio. Try another browser.'
  if (
    err instanceof ApiError &&
    (errorCode(err.detail) ?? err.code) === 'read_aloud_engine_missing'
  )
    return 'This Agnes has no voice engine installed. Ask an administrator.'
  return humanError(err)
}

function notReady(err: unknown): boolean {
  return err instanceof ApiError && (errorCode(err.detail) ?? err.code) === 'part_not_ready'
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

export interface ReadAloud {
  state: ReadAloudState
  plan: Plan | null
  rate: number
  start: () => void
  pause: () => void
  resume: () => void
  stop: () => void
  pickLanguage: (code: string) => void
  pickVoice: (voice: string) => void
  pickRate: (rate: number) => void
}

export function useReadAloud(
  api: ApiClient,
  artifactId: string,
  version: number | null,
  enabled: boolean,
): ReadAloud {
  const [state, setState] = useState<ReadAloudState>('idle')
  const [plan, setPlan] = useState<Plan | null>(null)
  const [rate, setRate] = useState<number>(storedRate)
  const rateRef = useRef(rate)
  const audio = useRef<HTMLAudioElement | null>(null)
  const urls = useRef(new Map<string, string>())
  const run = useRef(0)
  const at = useRef(0)
  const paused = useRef(false)

  const release = useCallback(() => {
    for (const url of urls.current.values()) URL.revokeObjectURL(url)
    urls.current.clear()
  }, [])

  const stop = useCallback(() => {
    run.current += 1
    paused.current = false
    const element = audio.current
    if (element) {
      element.pause()
      element.removeAttribute('src')
      element.load()
    }
    release()
    setState('idle')
  }, [release])

  const fetchPlan = useCallback(
    (query: { lang?: string; voice?: string }) =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/read-aloud', {
          params: {
            path: { artifact_id: artifactId },
            query: { ...(version ? { version } : {}), ...query },
          },
        }),
      ),
    [api, artifactId, version],
  )

  const fetchPart = useCallback(
    async (current: Plan, index: number): Promise<string> => {
      const key = `${current.version}:${current.voice}:${index}`
      const known = urls.current.get(key)
      if (known) return known
      const blob = await unwrap(
        api.GET('/api/artifacts/{artifact_id}/read-aloud/{index}', {
          params: {
            path: { artifact_id: artifactId, index },
            query: { version: current.version, voice: current.voice ?? '' },
          },
          parseAs: 'blob',
        }),
      )
      const url = URL.createObjectURL(blob as Blob)
      urls.current.set(key, url)
      return url
    },
    [api, artifactId],
  )

  const awaitPart = useCallback(
    async (start: Plan, index: number, ticket: number): Promise<Plan | null> => {
      let current = start
      for (let poll = 0; poll < POLL_LIMIT; poll += 1) {
        if (ticket !== run.current) return null
        if (current.voice && current.ready?.[index]) return current
        if (current.status === 'failed')
          throw new Error('The audio could not be prepared. Try again later.')
        if (current.status === 'ready' && current.voice && index >= current.chunks) return current
        await wait(POLL_MS)
        if (ticket !== run.current) return null
        current = await fetchPlan(current.voice ? { voice: current.voice } : {})
        setPlan(current)
      }
      throw new Error('The audio is taking too long to prepare. Try again later.')
    },
    [fetchPlan],
  )

  const playFrom = useCallback(
    async (index: number, start: Plan, ticket: number) => {
      const element = audio.current ?? (audio.current = new Audio())
      at.current = index
      if (!paused.current) setState('preparing')
      try {
        const current = await awaitPart(start, index, ticket)
        if (!current || ticket !== run.current) return
        if (index >= current.chunks) {
          stop()
          if (current.truncated)
            toast.info('Read aloud stopped before the end: this page is longer than it reads.')
          return
        }
        let url: string
        try {
          url = await fetchPart(current, index)
        } catch (err) {
          if (!notReady(err)) throw err
          await wait(POLL_MS)
          void playFrom(index, current, ticket)
          return
        }
        if (ticket !== run.current) return
        element.src = url
        element.playbackRate = rateRef.current
        element.onended = () => {
          if (ticket !== run.current) return
          void playFrom(index + 1, current, ticket)
        }
        if (paused.current) {
          setState('paused')
          return
        }
        await element.play()
        if (ticket !== run.current) return
        setState('playing')
      } catch (err) {
        if (ticket !== run.current) return
        stop()
        toast.error(readAloudError(err))
      }
    },
    [awaitPart, fetchPart, stop],
  )

  const begin = useCallback(
    async (query: { lang?: string; voice?: string }, index = 0, keepPaused = false) => {
      run.current += 1
      const ticket = run.current
      paused.current = keepPaused
      audio.current?.pause()
      if (!keepPaused) setState('preparing')
      try {
        const next = await fetchPlan(query)
        if (ticket !== run.current) return
        setPlan(next)
        void playFrom(index, next, ticket)
      } catch (err) {
        if (ticket !== run.current) return
        setState('idle')
        toast.error(readAloudError(err))
      }
    },
    [fetchPlan, playFrom],
  )

  useEffect(() => {
    stop()
    setPlan(null)
  }, [artifactId, version, enabled, stop])

  useEffect(
    () => () => {
      run.current += 1
      audio.current?.pause()
      release()
    },
    [release],
  )

  const unlock = () => {
    const element = audio.current ?? (audio.current = new Audio())
    element.src = SILENCE
    element.play().catch(() => undefined)
  }

  const rememberedVoice = (lang: string | undefined) => (lang ? stored(VOICE_KEY + lang) : null)

  return {
    state: enabled ? state : 'idle',
    plan,
    rate,
    start: () => {
      unlock()
      const voice = rememberedVoice(plan?.language)
      void begin(voice ? { voice } : plan?.language ? { lang: plan.language } : {})
    },
    pause: () => {
      paused.current = true
      audio.current?.pause()
      setState('paused')
    },
    resume: () => {
      paused.current = false
      const element = audio.current
      if (!element || !element.src || element.src === SILENCE) {
        void begin(plan?.voice ? { voice: plan.voice } : {}, at.current)
        return
      }
      void element
        .play()
        .then(() => setState('playing'))
        .catch((err: unknown) => toast.error(readAloudError(err)))
    },
    stop,
    pickLanguage: (code: string) => {
      const voice = rememberedVoice(code)
      const query = voice ? { voice } : { lang: code }
      if (state === 'idle') {
        void fetchPlan(query).then(setPlan, (err: unknown) => toast.error(readAloudError(err)))
        return
      }
      if (state !== 'paused') unlock()
      void begin(query, at.current, state === 'paused')
    },
    pickVoice: (voice: string) => {
      const language = plan?.languages.find((l) => (l.voices ?? []).some((v) => v.id === voice))?.code
      if (language) store(VOICE_KEY + language, voice)
      if (state === 'idle') {
        void fetchPlan({ voice }).then(setPlan, (err: unknown) => toast.error(readAloudError(err)))
        return
      }
      if (state !== 'paused') unlock()
      void begin({ voice }, at.current, state === 'paused')
    },
    pickRate: (next: number) => {
      setRate(next)
      rateRef.current = next
      store(RATE_KEY, String(next))
      if (audio.current) audio.current.playbackRate = next
    },
  }
}

function languageLabel(plan: Plan | null): string {
  return plan?.languages.find((l) => l.code === plan.language)?.label ?? plan?.language ?? ''
}

function settingsItems(reader: ReadAloud): OverflowMenuItem[] {
  const { plan, rate } = reader
  if (!plan) return []
  const check = (on: boolean) => (on ? <CheckIcon aria-hidden size={16} /> : <span aria-hidden />)
  const items: OverflowMenuItem[] = []
  if (plan.languages.length > 1)
    plan.languages.forEach((l, i) =>
      items.push({
        heading: i === 0 ? 'Language' : undefined,
        label: l.label,
        description: l.code === plan.detected_language ? 'Detected from the text' : undefined,
        icon: check(l.code === plan.language),
        onSelect: () => reader.pickLanguage(l.code),
        keepFocus: true,
      }),
    )
  const voices = plan.languages.find((l) => l.code === plan.language)?.voices ?? []
  if (voices.length > 1)
    voices.forEach((v, i) =>
      items.push({
        heading: i === 0 ? 'Voice' : undefined,
        label: v.name,
        icon: check(v.id === plan.voice),
        onSelect: () => reader.pickVoice(v.id),
        keepFocus: true,
      }),
    )
  RATES.forEach((r, i) =>
    items.push({
      heading: i === 0 ? 'Speed' : undefined,
      label: `${r}×`,
      icon: check(r === rate),
      onSelect: () => reader.pickRate(r),
      keepFocus: true,
    }),
  )
  return items
}

export function ReadAloudTools({ reader }: { reader: ReadAloud }) {
  const { state, plan } = reader
  const active = state !== 'idle'
  const settings = settingsItems(reader)
  return (
    <>
      {state === 'playing' ? (
        <IconButton
          label="Pause reading"
          tooltipPlacement="bottom"
          variant="invisible"
          size="icon-sm"
          onClick={reader.pause}
        >
          <Pause aria-hidden size={16} />
        </IconButton>
      ) : state === 'paused' ? (
        <IconButton
          label="Resume reading"
          tooltipPlacement="bottom"
          variant="invisible"
          size="icon-sm"
          onClick={reader.resume}
        >
          <Play aria-hidden size={16} />
        </IconButton>
      ) : state === 'preparing' ? (
        <IconButton
          label="Read aloud"
          variant="invisible"
          size="icon-sm"
          disabledReason={PREPARING_REASON}
        >
          <AudioLines aria-hidden size={16} />
        </IconButton>
      ) : (
        <IconButton
          label="Read aloud"
          tooltipPlacement="bottom"
          variant="invisible"
          size="icon-sm"
          onClick={reader.start}
        >
          <Volume2 aria-hidden size={16} />
        </IconButton>
      )}
      {active && (
        <>
          {settings.length > 0 && (
            <OverflowMenu
              label={`Reading settings: ${languageLabel(plan)}`}
              items={settings}
              trigger={
                <IconButton
                  label={`Reading settings: ${languageLabel(plan)}`}
                  tooltip="Language, voice and speed"
                  tooltipPlacement="bottom"
                  variant="invisible"
                  size="icon-sm"
                >
                  <span aria-hidden>{(plan?.language ?? '').toUpperCase()}</span>
                </IconButton>
              }
            />
          )}
          <IconButton
            label="Stop reading"
            tooltipPlacement="bottom"
            variant="invisible"
            size="icon-sm"
            onClick={reader.stop}
          >
            <Square aria-hidden size={16} />
          </IconButton>
        </>
      )}
    </>
  )
}

export function readAloudMenuItems(reader: ReadAloud): OverflowMenuItem[] {
  const { state } = reader
  if (state === 'idle') return [{ label: 'Read aloud', onSelect: reader.start }]
  const items: OverflowMenuItem[] = [
    state === 'playing'
      ? { label: 'Pause reading', onSelect: reader.pause }
      : state === 'paused'
        ? { label: 'Resume reading', onSelect: reader.resume }
        : { label: 'Read aloud', disabled: true, disabledReason: PREPARING_REASON },
  ]
  const settings = settingsItems(reader)
  if (settings.length) items.push({ label: 'Reading settings', items: settings })
  items.push({ label: 'Stop reading', onSelect: reader.stop })
  return items
}
