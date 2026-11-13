import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { sessionFetch } from '../../api/sessionExpiry'
import { Segmented, StateView } from '../../patterns'
import { computerKey, screenProbeKey, useStartComputer } from './api'
import { useEffect, useState } from 'react'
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
  const heldDisplay = computer.held ? (computer.held_screen?.display ?? null) : null
  const ownDefault = computer.held ? OWNER_SCREEN : (followed?.display ?? OWNER_SCREEN)
  const picked = choice ?? heldDisplay ?? ownDefault
  const shown = screens.find((screen) => screen.display === picked)
  const choiceGone = choice !== null && choice !== OWNER_SCREEN && !shown
  useEffect(() => {
    if (choiceGone) setChoice(null)
  }, [choiceGone])
  useEffect(() => {
    setChoice(null)
  }, [heldDisplay])
  const screenName = (display: string) => {
    const index = screens.findIndex((screen) => screen.display === display)
    const screen = screens[index]
    return screen?.agent_name ?? `Agent screen ${index + 1}`
  }
  const src = shown
    ? screenSrc({ id: computer.id, view_path: shown.view_path }, heldDisplay === shown.display)
    : screenSrc(computer, Boolean(computer.held) && heldDisplay === null)
  const serving = useScreenServing(computer, src, reachable)
  useEffect(() => {
    if (!reachable) client.removeQueries({ queryKey: screenProbeKey(computer.id) })
  }, [reachable, client, computer.id])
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
  if (status.label === COMPUTER_WORDS.starting || serving.isPending)
    return <StateView state="loading" message="Starting the computer" />
  if (serving.isError)
    return (
      <StateView
        state="failed"
        message="The screen did not come up. The computer is running, but its desktop is not answering yet."
        action={<Button onClick={() => void serving.refetch()}>Try again</Button>}
      />
    )
  return (
    <>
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
      <iframe
        key={src}
        src={src}
        title={shown ? `Screen of ${screenName(shown.display)}` : `Screen of ${computer.name}`}
        sandbox="allow-scripts allow-same-origin"
        style={{ aspectRatio: '16 / 9', width: '100%', border: 0 }}
      />
    </>
  )
}
