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
const SCREEN_ASPECT = { aspectRatio: '8 / 5' }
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

export interface ScreenPick {
  picked: string
  shown: ComputerScreenItem | undefined
  heldDisplay: string | null
  choose: (display: string) => void
  followOnly: boolean
}

export const NO_AGENT_SCREEN =
  'The agent has not opened its browser on this computer yet. Its screen shows here once it does.'
export const NO_AGENT_SCREEN_TO_TAKE = 'There is no agent screen to take control of yet.'

type ComputerScreenItem = NonNullable<Computer['screens']>[number]

export function useScreenPick(
  computer: Computer | undefined,
  follow?: ScreenFollow,
  pinned = false,
): ScreenPick {
  const screens = computer?.screens ?? []
  const followOnly = pinned && Boolean(computer?.browser)
  const [choice, setChoice] = useState<string | null>(null)
  const followed =
    screens.find((screen) => follow?.sessionId && screen.session_id === follow.sessionId) ??
    screens.find((screen) => follow?.agentId && screen.agent_id === follow.agentId)
  const heldDisplay = computer?.held ? (computer.held_screen?.display ?? null) : null
  const ownDefault = computer?.held ? OWNER_SCREEN : (followed?.display ?? OWNER_SCREEN)
  const picked = followOnly ? (followed?.display ?? '') : (choice ?? heldDisplay ?? ownDefault)
  const shown = followOnly ? followed : screens.find((screen) => screen.display === picked)
  const choiceGone = choice !== null && choice !== OWNER_SCREEN && !shown
  useEffect(() => {
    if (choiceGone) setChoice(null)
  }, [choiceGone])
  useEffect(() => {
    setChoice(null)
  }, [heldDisplay])
  return { picked, shown, heldDisplay, choose: setChoice, followOnly }
}

export function ComputerScreen({
  computer,
  follow,
  pick,
}: {
  computer: Computer
  follow?: ScreenFollow
  pick?: ScreenPick
}) {
  const client = useQueryClient()
  const start = useStartComputer()
  const status = computerStatus(computer, true)
  const live = computer.status === 'running' && status.label !== COMPUTER_WORDS.starting
  const reachable = live && status.tone !== 'unavailable'
  const screens = computer.screens ?? []
  const ownPick = useScreenPick(computer, follow, Boolean(follow))
  const { picked, shown, heldDisplay, choose, followOnly } = pick ?? ownPick
  const screenName = (display: string) => {
    const index = screens.findIndex((screen) => screen.display === display)
    const screen = screens[index]
    return screen?.agent_name ?? `Agent screen ${index + 1}`
  }
  const viewPath = shown?.view_path ?? computer.view_path
  const src = shown
    ? screenSrc({ id: computer.id, view_path: shown.view_path }, heldDisplay === shown.display)
    : screenSrc(computer, Boolean(computer.held) && heldDisplay === null)
  const serving = useScreenServing(
    computer,
    screenSrc({ id: computer.id, view_path: viewPath }, false),
    reachable,
  )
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
  if (followOnly && !shown && status.label !== COMPUTER_WORDS.starting)
    return <StateView state="empty" size="page" title="No screen yet" message={NO_AGENT_SCREEN} />
  const waiting = status.label === COMPUTER_WORDS.starting || serving.isPending
  return (
    <div
      ref={box}
      role={full ? 'dialog' : undefined}
      aria-modal={full ? true : undefined}
      aria-label={full ? `Screen of ${computer.name}` : undefined}
      onKeyDown={keepFocus}
      className={
        full
          ? 'tw:fixed tw:inset-0 tw:z-[1039] tw:flex tw:flex-col tw:gap-2 tw:bg-background tw:p-3'
          : 'tw:flex tw:flex-col tw:gap-2'
      }
    >
      <div className="tw:flex tw:items-center tw:gap-2">
        {screens.length > 0 && !followOnly ? (
          <Segmented
            type="single"
            size="small"
            aria-label="Screen to watch"
            value={shown ? picked : OWNER_SCREEN}
            onValueChange={(value) => {
              if (value) choose(value)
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
          <span data-enlarge className="tw:ml-auto">
            <Button
              variant="invisible"
              size="small"
              onClick={() => setFull(!full)}
              aria-label={full ? 'Back to the page' : 'Enlarge the screen'}
              title={full ? 'Back to the page' : 'Enlarge the screen'}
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
          className={full ? 'tw:min-h-0 tw:w-full tw:flex-1 tw:border-0' : 'tw:w-full tw:border-0'}
          style={full ? undefined : SCREEN_ASPECT}
        />
      )}
    </div>
  )
}
