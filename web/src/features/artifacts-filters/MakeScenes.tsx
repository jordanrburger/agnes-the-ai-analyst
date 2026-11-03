import { useEffect, useState, type CSSProperties, type ReactElement, type ReactNode } from 'react'
import { pluralWord } from '../../patterns/pluralize'

export type SceneKey = 'report' | 'deck' | 'living' | 'dashboard' | 'tool' | 'form'

function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
  )
}

function useSteps(durations: readonly number[], finalStep: number): number {
  const [step, setStep] = useState(() => (prefersReducedMotion() ? finalStep : 0))
  useEffect(() => {
    if (prefersReducedMotion()) return
    const timer = window.setTimeout(
      () => setStep((current) => (current + 1) % durations.length),
      durations[step],
    )
    return () => window.clearTimeout(timer)
  }, [step, durations])
  return step
}

function Window({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="make-win">
      <div className="make-win__bar" aria-hidden>
        <i />
        <i />
        <i />
        <span>{name}</span>
      </div>
      <div className="make-win__body">{children}</div>
    </div>
  )
}

const delay = (ms: number): CSSProperties => ({ animationDelay: `${ms}ms` })

const REPORT_LOOP_MS = 5200

function ReportScene() {
  const [run, setRun] = useState(0)
  useEffect(() => {
    if (prefersReducedMotion()) return
    const timer = window.setInterval(() => setRun((n) => n + 1), REPORT_LOOP_MS)
    return () => window.clearInterval(timer)
  }, [])
  return (
    <Window name="pricing-research" key={run}>
      <div className="make-row">
        <span className="make-bar make-bar--title make-grow" style={{ width: '62%' }} />
        <span className="make-badge make-pop" style={delay(200)}>
          v1
        </span>
      </div>
      <span className="make-bar make-grow" style={{ width: '96%', ...delay(350) }} />
      <span className="make-bar make-grow" style={{ width: '88%', ...delay(450) }} />
      <span className="make-bar make-grow" style={{ width: '72%', ...delay(550) }} />
      <p className="make-summary make-rise" style={delay(900)}>
        <b>Summary</b>Mid-market churn doubles above a 12% price rise; enterprise barely moves.
      </p>
      <div className="make-chips">
        {['pricing', 'churn', 'mid-market'].map((tag, index) => (
          <span key={tag} className="make-chip make-pop" style={delay(1300 + index * 100)}>
            {tag}
          </span>
        ))}
      </div>
    </Window>
  )
}

const DECK_STEPS = [1900, 1900, 1900] as const
const DECK_BARS = [38, 46, 44, 52, 58, 70, 82]

function DeckScene() {
  const step = useSteps(DECK_STEPS, 1)
  return (
    <div>
      <div className="make-slide">
        <div className={step === 0 ? 'make-slide__page is-on' : 'make-slide__page'}>
          <span className="make-kicker">Board review · Q3</span>
          <span className="make-slide__headline">Where the quarter landed</span>
        </div>
        <div className={pluralWord(step, 'make-slide__page is-on', 'make-slide__page')}>
          <span className="make-kicker">Closing ARR</span>
          <span className="make-slide__number">$20.9M</span>
          <span className="make-slide__bars">
            {DECK_BARS.map((height, index) => (
              <i
                key={index}
                className={index === DECK_BARS.length - 1 ? 'is-last' : undefined}
                style={{ height: `${height}%` }}
              />
            ))}
          </span>
        </div>
        <div className={step === 2 ? 'make-slide__page is-on' : 'make-slide__page'}>
          <span className="make-kicker">Next quarter</span>
          {['Close two enterprise renewals', 'Ship usage-based pricing', 'Hire an EMEA lead'].map(
            (line) => (
              <span key={line} className="make-slide__point">
                {line}
              </span>
            ),
          )}
        </div>
      </div>
      <div className="make-dots" aria-hidden>
        {DECK_STEPS.map((_, index) => (
          <i key={index} className={index === step ? 'is-on' : undefined} />
        ))}
      </div>
    </div>
  )
}

const LIVING_STEPS = [1300, 1700, 2000] as const

function LivingScene() {
  const step = useSteps(LIVING_STEPS, 1)
  const mark = (line: 'a' | 'b' | 'c') =>
    (step === 1 && line === 'a') || (step === 2 && line === 'c')
      ? 'make-line is-added'
      : step === 1 && line === 'b'
        ? 'make-line is-removed'
        : 'make-line'
  return (
    <Window name="checkout-feedback">
      <div className="make-versions">
        <div className="make-versions__rail">
          {['v1', 'v2', 'v3'].map((name, index) => (
            <span key={name} className={index === step ? 'make-version is-on' : 'make-version'}>
              {name}
            </span>
          ))}
        </div>
        <div>
          <span className="make-line">
            <span className="make-bar" style={{ width: '90%' }} />
          </span>
          <span className={mark('a')}>
            <span className="make-bar" />
          </span>
          <span className={mark('b')}>
            <span className="make-bar" style={{ width: '70%' }} />
          </span>
          <span className="make-line">
            <span className="make-bar" style={{ width: '84%' }} />
          </span>
          <span className={mark('c')}>
            <span className="make-bar" style={{ width: '60%' }} />
          </span>
          <p className="make-changes">
            {step === 0
              ? 'First version'
              : pluralWord(step, '2 changes since v1', '1 change since v2')}
          </p>
        </div>
      </div>
    </Window>
  )
}

const FORM_ANSWER = 'Shorter intro, longer demo'
const FORM_STEPS = [300, 180, 180, 180, 400, 1250, 160, 2600] as const

function FormScene() {
  const step = useSteps(FORM_STEPS, 7)
  const stars = Math.min(4, step)
  const [typed, setTyped] = useState(() => (prefersReducedMotion() ? FORM_ANSWER.length : 0))
  useEffect(() => {
    if (prefersReducedMotion()) return
    if (step < 5) return setTyped(0)
    if (step > 5) return setTyped(FORM_ANSWER.length)
    const timer = window.setInterval(
      () => setTyped((count) => Math.min(FORM_ANSWER.length, count + 1)),
      45,
    )
    return () => window.clearInterval(timer)
  }, [step])
  return (
    <Window name="workshop-feedback">
      <span className="make-kicker">How was the workshop?</span>
      <span className="make-stars" aria-hidden>
        {[1, 2, 3, 4, 5].map((n) => (
          <i key={n} className={n <= stars ? 'is-on' : undefined}>
            ★
          </i>
        ))}
      </span>
      <span className="make-kicker">One thing to change</span>
      <span className="make-input">{FORM_ANSWER.slice(0, typed)}</span>
      <span className={step === 6 ? 'make-submit is-pressed' : 'make-submit'}>Send</span>
      <span className="make-saved">
        <span className="make-saved__row">
          <span>“More time for questions”</span>
          <span className="make-saved__meta">Olga · 2 h ago</span>
        </span>
        {step >= 7 && (
          <span className="make-saved__row is-new">
            <span>“{FORM_ANSWER}”</span>
            <span className="make-saved__meta">Saved · just now</span>
          </span>
        )}
      </span>
    </Window>
  )
}

function BentoDashboardScene() {
  return (
    <div className="make-bento make-bento--dash">
      <div className="make-bento__card">
        <span className="make-bento__kicker">Weekly active</span>
        <span className="make-bento__figure">
          12.4k<em>+18%</em>
        </span>
        <svg
          className="make-bento__line"
          viewBox="0 0 240 80"
          preserveAspectRatio="none"
          aria-hidden
        >
          <path
            className="make-bento__area"
            d="M0 70 L30 62 L60 64 L90 50 L120 54 L150 38 L180 40 L210 22 L240 12 L240 80 L0 80 Z"
          />
          <path
            className="make-bento__stroke"
            d="M0 70 L30 62 L60 64 L90 50 L120 54 L150 38 L180 40 L210 22 L240 12"
          />
        </svg>
      </div>
      <div className="make-bento__card make-bento__card--bars">
        <span className="make-bento__kicker">New accounts</span>
        <span className="make-bento__bars" aria-hidden>
          {[34, 48, 40, 56, 50, 64, 86].map((height, index) => (
            <i
              key={index}
              className={index === 6 ? 'is-top' : undefined}
              style={{ height: `${height}%`, animationDelay: `${600 + index * 90}ms` }}
            />
          ))}
        </span>
      </div>
    </div>
  )
}

const BENTO_TOOL_ROWS = ['Northwind', 'Contoso', 'Fabrikam', 'Tailspin'] as const

function BentoToolScene() {
  return (
    <div className="make-bento make-bento--tool">
      <div className="make-bento__card">
        <span className="make-bento__kicker">Accounts explorer</span>
        <span className="make-bento__chips" aria-hidden>
          <i>All</i>
          <i className="make-bento__chip-flip">EMEA</i>
          <i>US</i>
        </span>
        <span className="make-bento__rows" aria-hidden>
          {BENTO_TOOL_ROWS.map((name, index) => (
            <span
              key={name}
              className={pluralWord(index, 'make-bento__row is-picked', 'make-bento__row')}
            >
              <i />
              <b style={{ width: `${70 - index * 9}%` }} />
            </span>
          ))}
        </span>
      </div>
      <span className="make-bento__cursor make-bento__cursor--a" aria-hidden>
        <svg viewBox="0 0 24 24">
          <path d="M5 3l14 8-6 2-3 6z" />
        </svg>
        <em>Lea</em>
      </span>
      <span className="make-bento__cursor make-bento__cursor--b" aria-hidden>
        <svg viewBox="0 0 24 24">
          <path d="M5 3l14 8-6 2-3 6z" />
        </svg>
        <em>Tomas</em>
      </span>
    </div>
  )
}

const SCENES: Record<SceneKey, () => ReactElement> = {
  report: ReportScene,
  deck: DeckScene,
  living: LivingScene,
  dashboard: BentoDashboardScene,
  tool: BentoToolScene,
  form: FormScene,
}

export function MakeScene({ scene }: { scene: SceneKey }) {
  const Scene = SCENES[scene]
  return (
    <div className="make-scene" aria-hidden>
      <Scene />
    </div>
  )
}

export function useTyped(text: string): number {
  const [count, setCount] = useState(() => (prefersReducedMotion() ? text.length : 0))
  useEffect(() => {
    if (prefersReducedMotion()) return setCount(text.length)
    setCount(0)
    const timer = window.setInterval(
      () =>
        setCount((current) => {
          if (current + 2 >= text.length) window.clearInterval(timer)
          return Math.min(text.length, current + 2)
        }),
      16,
    )
    return () => window.clearInterval(timer)
  }, [text])
  return count
}
