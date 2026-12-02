import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext, useRouter } from '@tanstack/react-router'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { Nav } from '../bootstrap'
import type { components } from '../api/schema'
import { launchTourAt, telegramBot, WELCOME_TOUR } from '../features/chat/shellBridge'
import { AppLink } from '../patterns/AppLink'
import { toast } from '../patterns/toast'
import { Glyphs } from './railIcons'
import { pluralWord } from '../patterns/pluralize'

type Journey = components['schemas']['JourneyState']
type PopoverState = 'idle' | 'open' | 'closed'

const JOURNEY_SKIPPED = { key: 'agnes.journey.skipped', attr: 'data-journey-skipped' }
const SETUP_SKIPPED = { key: 'agnes.setupchain.skipped', attr: 'data-setupchain-skipped' }
const RESTART: components['schemas']['JourneyUpdateBody'] = {
  onboarded: false,
  first_asked: false,
  stack_setup_done: false,
  explored_stack: false,
  catalog_discovered: false,
  use_anywhere: false,
  agent_created: false,
}

function stored(flag: { key: string }): boolean {
  try {
    return localStorage.getItem(flag.key) === '1'
  } catch {
    return false
  }
}

function useSkipped(flag: { key: string; attr: string }) {
  const [skipped, setSkippedState] = useState(() => stored(flag))
  useEffect(() => {
    if (skipped) document.documentElement.setAttribute(flag.attr, '1')
    else document.documentElement.removeAttribute(flag.attr)
  }, [skipped, flag])
  const setSkipped = useCallback(
    (next: boolean) => {
      try {
        if (next) localStorage.setItem(flag.key, '1')
        else localStorage.removeItem(flag.key)
      } catch {
        void 0
      }
      setSkippedState(next)
    },
    [flag],
  )
  return [skipped, setSkipped] as const
}

export function usePopover(onOpen: () => void) {
  const [state, setState] = useState<PopoverState>('idle')
  const wrap = useRef<HTMLDivElement>(null)
  const toggle = useRef<HTMLButtonElement>(null)
  const setOpen = useCallback(
    (open: boolean) => {
      if (open) onOpen()
      setState(open ? 'open' : 'closed')
    },
    [onOpen],
  )
  useEffect(() => {
    if (state !== 'open') return
    const onClick = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setState('closed')
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      setState('closed')
      toggle.current?.focus()
    }
    document.addEventListener('click', onClick)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('click', onClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [state])
  return {
    isOpen: state === 'open',
    setOpen,
    wrap,
    toggle,
    className: state === 'open' ? ' is-open' : state === 'closed' ? ' is-closed' : '',
    onMouseLeave: () => {
      if (state === 'closed' && !wrap.current?.contains(document.activeElement)) setState('idle')
    },
    onToggle: (e: { stopPropagation: () => void }) => {
      e.stopPropagation()
      setOpen(state !== 'open')
    },
  }
}

export type RailCards = ReturnType<typeof useRailCards>

export function useRailCards(
  nav: Nav,
  pathname: string,
  adminPage: boolean,
  closeMenus: () => void,
) {
  const { api } = useRouteContext({ from: '__root__' })
  const queryClient = useQueryClient()
  const setupPending = !!nav.setup
  const setupCard = setupPending && pathname !== '/admin'
  const getStarted = !setupPending && !!nav.can.can_chat && !adminPage && !!nav.can.onboarding
  const [, setJourneySkipped] = useSkipped(JOURNEY_SKIPPED)
  const [, setSetupSkipped] = useSkipped(SETUP_SKIPPED)
  const setup = usePopover(closeMenus)
  const focusSetup = useRef(false)
  const journeyCard = usePopover(closeMenus)

  const journey = useQuery({
    queryKey: ['chat', 'journey'],
    enabled: getStarted,
    staleTime: 30_000,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET('/api/chat/journey', { signal })
      if (error || !data) throw new Error('Could not read the getting started checklist')
      return data
    },
  })

  useEffect(() => {
    const refresh = () => void queryClient.invalidateQueries({ queryKey: ['chat', 'journey'] })
    document.addEventListener('agnes:journey-refresh', refresh)
    return () => document.removeEventListener('agnes:journey-refresh', refresh)
  }, [queryClient])

  const restartJourney = useCallback(
    (fromMenu: boolean) => {
      const key = ['chat', 'journey']
      const current = queryClient.getQueryData<Journey>(key)
      void api
        .PUT('/api/chat/journey', { body: RESTART })
        .then(({ data, error }) => {
          if (error || !data) throw new Error('the server refused the reset')
          setJourneySkipped(false)
          queryClient.setQueryData(key, data)
          if (fromMenu) {
            journeyCard.setOpen(true)
            toast.success('Getting started restarted')
          }
        })
        .catch((err: unknown) => {
          if (current) queryClient.setQueryData(key, current)
          toast.error(
            `Could not restart getting started: ${err instanceof Error ? err.message : String(err)}. Try again.`,
          )
        })
    },
    [api, queryClient, setJourneySkipped, journeyCard],
  )

  const showSetup = useCallback(() => {
    if (!setupCard) {
      const section = document.getElementById('admin-setup')
      const trigger = section?.querySelector<HTMLElement>('[aria-expanded], summary, button, a')
      if (trigger?.getAttribute('aria-expanded') === 'false') trigger.click()
      section?.scrollIntoView({ block: 'start' })
      trigger?.focus()
      return
    }
    setSetupSkipped(false)
    focusSetup.current = true
    setup.setOpen(true)
  }, [setupCard, setSetupSkipped, setup])

  useEffect(() => {
    if (!focusSetup.current || !setup.isOpen) return
    focusSetup.current = false
    setup.toggle.current?.focus()
  })

  return {
    setupPending,
    setupCard,
    getStarted,
    setJourneySkipped,
    setSetupSkipped,
    setup,
    journeyCard,
    journey: journey.data,
    restartJourney,
    showSetup,
  }
}

function IconBtnSvg({ children }: { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="14"
      height="14"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  )
}

const chevron = (
  <IconBtnSvg>
    <path d="m6 9 6 6 6-6" />
  </IconBtnSvg>
)

export function RailFootCards({ nav, cards }: { nav: Nav; cards: RailCards }) {
  if (cards.setupCard && nav.setup) return <SetupChainCard setup={nav.setup} cards={cards} />
  if (cards.getStarted) return <GetStartedCard nav={nav} cards={cards} />
  return null
}

function SetupChainCard({ setup, cards }: { setup: NonNullable<Nav['setup']>; cards: RailCards }) {
  const popover = cards.setup
  const hint = `${setup.remaining} ${pluralWord(setup.remaining, 'step', 'steps')} left`
  return (
    <div
      className={`rail-getstarted rail-setupchain${popover.className}`}
      id="railSetupChain"
      ref={popover.wrap}
      onMouseLeave={popover.onMouseLeave}
    >
      <button
        type="button"
        className="rail-i rail-setup"
        id="rail-setupchain-toggle"
        ref={popover.toggle}
        aria-expanded={popover.isOpen}
        aria-controls="rail-setupchain-panel"
        aria-label={`Finish setup — ${hint}`}
        onClick={popover.onToggle}
      >
        <Glyphs.checklist />
        <span className="rail-i-label" data-hint={hint}>
          Finish setup
        </span>
        <span className="rail-i-count" aria-hidden="true" title={hint}>
          {setup.remaining}
        </span>
      </button>
      <div
        className="rail-getstarted-panel"
        id="rail-setupchain-panel"
        role="region"
        aria-label="Setup steps"
      >
        <div className="rail-setupchain-head">
          <span className="rail-setupchain-title">Finish setup</span>
          <span className="rail-setupchain-sub">
            {setup.done} done · {setup.remaining} left
          </span>
          <button
            type="button"
            className="cloud-chat-journey-iconbtn"
            data-rail-popover-collapse=""
            data-tip="Close the setup steps"
            aria-label="Close the setup steps"
            onClick={(e) => {
              e.stopPropagation()
              popover.setOpen(false)
            }}
          >
            {chevron}
          </button>
        </div>
        <ul className="rail-setupchain-list">
          {setup.steps.map((step) => (
            <li
              key={step.href + step.label}
              className={[
                'rail-setupchain-step',
                step.done ? 'is-done' : '',
                step.failed ? 'is-failed' : '',
              ]
                .filter(Boolean)
                .join(' ')}
            >
              <AppLink href={step.href} onClick={() => popover.setOpen(false)}>
                <span className="rail-setupchain-mark" aria-hidden="true">
                  {step.done ? '✓' : step.failed ? '!' : '→'}
                </span>
                <span className="rail-setupchain-label">{step.label}</span>
                {step.failed ? <span className="rail-setupchain-note">could not check</span> : null}
              </AppLink>
            </li>
          ))}
        </ul>
        <AppLink
          className="rail-setupchain-all"
          href="/admin"
          onClick={() => popover.setOpen(false)}
        >
          Open setup on Admin →
        </AppLink>
        <button
          type="button"
          className="cloud-chat-journey-finish"
          data-setupchain-skip=""
          onClick={() => {
            popover.setOpen(false)
            cards.setSetupSkipped(true)
            toast.success('Setup steps hidden — bring them back from the Help menu')
          }}
        >
          Hide setup steps
        </button>
      </div>
    </div>
  )
}

interface StepMeta {
  label: string
  why: string
  href: string
  tour?: { id: string; step: string }
}

function stepMeta(
  key: string,
  brand: string,
  named: boolean,
  connectPage: boolean,
): StepMeta | null {
  switch (key) {
    case 'first_asked':
      return {
        label: 'Ask your first question',
        why: `Start from your real goal so ${brand} can shape onboarding around what you need.`,
        href: '/chat',
        tour: { id: WELCOME_TOUR, step: 'ask' },
      }
    case 'stack_setup_done':
      return {
        label: 'Add knowledge to your agents',
        why: `Your agents draw only on what you add — give them the right company knowledge and ${brand} answers usefully.`,
        href: named ? '/marketplace' : '/library',
        tour: { id: WELCOME_TOUR, step: 'in-stack' },
      }
    case 'use_anywhere':
      if (connectPage)
        return {
          label: `Use ${brand} in your AI tool`,
          why: `Ask ${brand} from Claude or the tool you already use, with the same company data and the same access you have here.`,
          href: '/connect',
        }
      return {
        label: `Take ${brand} to your tools`,
        why: `Reuse the same trusted company context in Claude Code, Cursor, and VS Code — and pick where ${brand} reaches you when a long run finishes.`,
        href: '/home#connect',
        tour: { id: 'connect', step: 'connect' },
      }
    default:
      return null
  }
}

function GetStartedCard({ nav, cards }: { nav: Nav; cards: RailCards }) {
  const { api } = useRouteContext({ from: '__root__' })
  const router = useRouter()
  const popover = cards.journeyCard
  const brand = nav.brand.short
  const named = !!nav.can.named_browse_destinations
  const connectPage = !!nav.can.connect_page
  const journey = cards.journey
  const bot = telegramBot()
  const telegram = useQuery({
    queryKey: ['telegram', 'status'],
    enabled: !!bot && !!journey,
    staleTime: 60_000,
    queryFn: async ({ signal }) => {
      const { data } = await api.GET('/api/telegram/status', { signal })
      return !!data?.linked
    },
  })

  const stepKeys = nav.journey?.steps ?? []
  const stepDone = (k: string) => !!journey && Reflect.get(journey, k) === true
  const knownDone = journey ? stepKeys.filter(stepDone).length : (nav.journey?.done ?? null)
  const counts = knownDone === null ? null : { done: knownDone, total: stepKeys.length }
  const complete = counts ? counts.done >= counts.total : false
  const left = counts ? Math.max(counts.total - counts.done, 0) : null
  const leftText = left === null ? undefined : `${left} ${pluralWord(left, 'step', 'steps')} left`

  const go = (href: string) => {
    popover.setOpen(false)
    void router.navigate({ href })
  }
  const run = (meta: StepMeta) => {
    if (!meta.tour) return go(meta.href)
    void launchTourAt(meta.tour.id, meta.tour.step).then((ok) => ok || go(meta.href))
  }

  const steps = stepKeys.flatMap((k) => {
    const meta = stepMeta(k, brand, named, connectPage)
    return meta ? [{ k, done: stepDone(k), ...meta }] : []
  })
  const next = steps.findIndex((s) => !s.done)

  return (
    <div
      className={`rail-getstarted${complete ? ' is-complete' : ''}${popover.className}`}
      id="railGetStarted"
      data-brand-short={brand}
      ref={popover.wrap}
      onMouseLeave={popover.onMouseLeave}
    >
      <button
        type="button"
        className="rail-i rail-getstarted-btn"
        id="rail-getstarted-toggle"
        ref={popover.toggle}
        aria-expanded={popover.isOpen}
        aria-controls="rail-getstarted-panel"
        aria-label={
          counts ? `Getting started — ${counts.done} of ${counts.total} steps complete` : undefined
        }
        onClick={popover.onToggle}
      >
        <Glyphs.checklist />
        <span
          className="rail-i-label rail-getstarted-title"
          id="rail-getstarted-title"
          data-hint={leftText}
        >
          Getting started
        </span>
        <span
          className="rail-i-count rail-getstarted-count"
          id="rail-getstarted-count"
          aria-hidden="true"
          title={leftText}
        >
          {left ?? ''}
        </span>
      </button>
      <div
        className="rail-getstarted-panel"
        id="rail-getstarted-panel"
        role="region"
        aria-label="Getting started"
      >
        <div id="chat-journey" className="cloud-chat-journey" hidden={!journey}>
          {journey && counts ? (
            <>
              <div className="cloud-chat-journey-head">
                <h3>Getting started</h3>
                {complete ? <span className="cloud-chat-journey-badge">Complete ✓</span> : null}
                <div className="cloud-chat-journey-actions">
                  <button
                    type="button"
                    className="cloud-chat-journey-iconbtn"
                    data-journey-replay=""
                    data-tip={`Replay the ${brand} tour`}
                    aria-label={`Replay the ${brand} tour`}
                    onClick={() =>
                      void launchTourAt(WELCOME_TOUR).then((ok) => ok || go('/library'))
                    }
                  >
                    <IconBtnSvg>
                      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
                      <path d="M3 3v5h5" />
                    </IconBtnSvg>
                  </button>
                  <button
                    type="button"
                    className="cloud-chat-journey-iconbtn"
                    data-rail-popover-collapse=""
                    data-tip="Close the checklist"
                    aria-label="Close the getting started checklist"
                    onClick={(e) => {
                      e.stopPropagation()
                      popover.setOpen(false)
                    }}
                  >
                    {chevron}
                  </button>
                </div>
              </div>
              <p className="cloud-chat-journey-sub">
                {complete
                  ? `All ${counts.total} steps done — you can start over any time.`
                  : `${counts.done} of ${counts.total} done`}
              </p>
              <div className="cloud-chat-journey-list">
                {steps.map((s, i) => {
                  const cls = s.done ? 'done' : i === next ? 'active' : 'todo'
                  return (
                    <JourneyStep
                      key={s.k}
                      cls={cls}
                      meta={s}
                      stepKey={s.k}
                      onRun={() => run(s)}
                      sub={
                        s.k === 'use_anywhere' && bot ? (
                          <AppLink
                            className={`cloud-chat-journey-sub-action${telegram.data ? ' is-linked' : ''}`}
                            href="/settings/notifications"
                            onClick={() => popover.setOpen(false)}
                          >
                            {telegram.data
                              ? 'Telegram connected ✓'
                              : `Choose where ${brand} reaches you`}
                          </AppLink>
                        ) : null
                      }
                    />
                  )
                })}
              </div>
              {complete ? (
                <button
                  type="button"
                  className="cloud-chat-journey-finish"
                  data-journey-restart=""
                  onClick={() => cards.restartJourney(false)}
                >
                  Restart getting started
                </button>
              ) : (
                <button
                  type="button"
                  className="cloud-chat-journey-finish"
                  data-journey-finish-all=""
                  onClick={() => {
                    cards.setJourneySkipped(true)
                    toast.success('Getting started hidden — bring it back from the Help menu')
                  }}
                >
                  Hide getting started
                </button>
              )}
            </>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function JourneyStep({
  cls,
  meta,
  stepKey,
  onRun,
  sub,
}: {
  cls: 'done' | 'active' | 'todo'
  meta: StepMeta
  stepKey: string
  onRun: () => void
  sub: ReactNode
}) {
  return (
    <>
      <button
        type="button"
        className={`cloud-chat-journey-step ${cls}`}
        data-journey-go={meta.href}
        data-journey-tour={meta.tour?.id}
        data-journey-tour-step={meta.tour?.step}
        data-journey-key={stepKey}
        onClick={onRun}
      >
        <span className="cloud-chat-journey-mark" aria-hidden="true">
          {cls === 'done' ? '✓' : cls === 'active' ? '→' : '•'}
        </span>
        <span className="cloud-chat-journey-body">
          <span className="cloud-chat-journey-label">{meta.label}</span>
          {cls === 'active' ? <span className="cloud-chat-journey-why">{meta.why}</span> : null}
        </span>
      </button>
      {sub}
    </>
  )
}
