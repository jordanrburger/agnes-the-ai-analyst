import { Button } from '@keboola/design'
import { Maximize2Icon, Minimize2Icon } from '@keboola/design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { sessionFetch } from '../../api/sessionExpiry'
import { Segmented, StateView } from '../../patterns'
import { computerKey, screenProbeKey, useStartComputer } from './api'
import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import {
  COMPUTER_WORDS,
  OWN_ASLEEP_LINE,
  computerStatus,
  isAsleep,
  screenSrc,
  type Computer,
} from './model'

const PROBE_MS = 3000
const PROBE_TRIES = 40

const OWNER_SCREEN = 'owner'

function useScreenServing(computer: Computer, src: string, enabled: boolean) {
  return useQuery({
    queryKey: [...screenProbeKey(computer.id), src],
    enabled,
    retry: PROBE_TRIES,
    retryDelay: PROBE_MS,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
    queryFn: async () => {
      const res = await sessionFetch(src, { credentials: 'include' })
      void res.body?.cancel()
      if (!res.ok) throw new ApiError(`${res.status}`, res.status)
      return true
    },
  })
}

export interface ScreenFollow {
  sessionId?: string | null
  agentId?: string | null
}

export function ComputerScreen({
  computer,
  follow,
}: {
  computer: Computer
  follow?: ScreenFollow
}) {
  const client = useQueryClient()
  const start = useStartComputer()
  const status = computerStatus(computer, true)
  const live = computer.status === 'running' && status.label !== COMPUTER_WORDS.starting
  const reachable = live && status.tone !== 'unavailable'
  const screens = computer.screens ?? []
  const [choice, setChoice] = useState<string | null>(null)
  const followed =
    screens.find((screen) => follow?.sessionId && screen.session_id === follow.sessionId) ??
    screens.find((screen) => follow?.agentId && screen.agent_id === follow.agentId)
  const picked = choice ?? (computer.held ? OWNER_SCREEN : (followed?.display ?? OWNER_SCREEN))
  const shown = screens.find((screen) => screen.display === picked)
  const choiceGone = choice !== null && choice !== OWNER_SCREEN && !shown
  useEffect(() => {
    if (choiceGone) setChoice(null)
  }, [choiceGone])
  const screenName = (display: string) => {
    const index = screens.findIndex((screen) => screen.display === display)
    const screen = screens[index]
    return screen?.agent_name ?? `Agent screen ${index + 1}`
  }
  const src = shown
    ? screenSrc({ id: computer.id, view_path: shown.view_path }, false)
    : screenSrc(computer, Boolean(computer.held))
  const serving = useScreenServing(computer, src, reachable)
  useEffect(() => {
    if (!reachable) client.removeQueries({ queryKey: screenProbeKey(computer.id) })
  }, [reachable, client, computer.id])
  const box = useRef<HTMLDivElement>(null)
  const [full, setFull] = useState(false)
  useEffect(() => {
    if (!full) return
    const leave = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      setFull(false)
    }
    window.addEventListener('keydown', leave, true)
    box.current?.querySelector<HTMLElement>('[data-enlarge] button')?.focus()
    return () => window.removeEventListener('keydown', leave, true)
  }, [full])
  const keepFocus = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!full || event.key !== 'Tab' || !box.current) return
    const stops = [
      ...box.current.querySelectorAll<HTMLElement>('button, [role="radio"], iframe'),
    ].filter((el) => el.tabIndex >= 0 && !el.hasAttribute('disabled'))
    const first = stops[0]
    const last = stops.at(-1)
    if (!first || !last) return
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }
  const startButton = (label: string) => (
    <Button variant="primary" disabled={start.isPending} onClick={() => start.mutate(computer)}>
      {start.isPending ? 'Starting…' : label}
    </Button>
  )
  if (isAsleep(computer))
    return (
      <StateView
        state="empty"
        message={
          computer.is_default
            ? 'This computer is asleep. Start it to see its screen.'
            : `This computer is asleep. Start it to see its screen. ${OWN_ASLEEP_LINE}`
        }
        action={startButton('Start')}
      />
    )
  if (computer.status === 'error')
    return (
      <StateView
        state="failed"
        message="This computer did not come up. Start it again, and reset it from the menu if it keeps failing."
        action={startButton('Start')}
      />
    )
  if (status.tone === 'unavailable')
    return (
      <StateView
        state="failed"
        message={humanError(new ApiError('503', 503, [], 'computers_runner_unavailable'))}
        action={
          <Button
            onClick={() => void client.invalidateQueries({ queryKey: computerKey(computer.id) })}
          >
            Try again
          </Button>
        }
      />
    )
  const waiting = status.label === COMPUTER_WORDS.starting || serving.isPending
  return (
    <div
      ref={box}
      role={full ? 'dialog' : undefined}
      aria-modal={full ? true : undefined}
      aria-label={full ? `Screen of ${computer.name}` : undefined}
      onKeyDown={keepFocus}
      style={
        full
          ? {
              position: 'fixed',
              inset: 0,
              zIndex: 1000,
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
              padding: 12,
              background: 'var(--ds-surface)',
            }
          : { display: 'flex', flexDirection: 'column', gap: 8 }
      }
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        {screens.length > 0 ? (
          <Segmented
            type="single"
            size="small"
            aria-label="Screen to watch"
            value={shown ? picked : OWNER_SCREEN}
            onValueChange={(value) => {
              if (value) setChoice(value)
            }}
          >
            <Segmented.Item value={OWNER_SCREEN}>Your screen</Segmented.Item>
            {screens.map((screen) => (
              <Segmented.Item key={screen.display} value={screen.display}>
                {screenName(screen.display)}
              </Segmented.Item>
            ))}
          </Segmented>
        ) : null}
        {full || (!waiting && !serving.isError) ? (
          <span data-enlarge style={{ marginLeft: 'auto' }}>
            <Button
              variant="invisible"
              size="small"
              onClick={() => setFull(!full)}
              aria-label={full ? 'Back to the page' : 'Enlarge the screen'}
              title={full ? 'Back to the page' : 'Enlarge the screen'}
              aria-pressed={full}
            >
              {full ? (
                <Minimize2Icon aria-hidden size={16} />
              ) : (
                <Maximize2Icon aria-hidden size={16} />
              )}
            </Button>
          </span>
        ) : null}
      </div>
      {waiting ? (
        <StateView state="loading" message="Starting the computer" />
      ) : serving.isError ? (
        <StateView
          state="failed"
          message="The screen did not come up. The computer is running, but its desktop is not answering yet."
          action={<Button onClick={() => void serving.refetch()}>Try again</Button>}
        />
      ) : (
        <iframe
          key={src}
          src={src}
          title={shown ? `Screen of ${screenName(shown.display)}` : `Screen of ${computer.name}`}
          sandbox="allow-scripts allow-same-origin"
          style={
            full
              ? { flex: '1 1 auto', minHeight: 0, width: '100%', border: 0 }
              : { aspectRatio: '16 / 9', width: '100%', border: 0 }
          }
        />
      )}
    </div>
  )
}
