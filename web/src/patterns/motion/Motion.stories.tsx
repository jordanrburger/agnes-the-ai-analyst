import type { Decorator, Meta, StoryObj } from '@storybook/react-vite'
import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { AgentAvatar } from '../AgentAvatar'
import { AiBeam, Iridescence, ThinkingOrb, useAvatarLife, VoiceGlow } from '.'

const NewLook: Decorator = (Story) => {
  const [ready, setReady] = useState(false)
  useLayoutEffect(() => {
    const root = document.documentElement
    const before = root.dataset.look
    root.dataset.look = 'next'
    setReady(true)
    return () => {
      if (before === undefined) delete root.dataset.look
      else root.dataset.look = before
    }
  }, [])
  return ready ? <Story /> : <></>
}

const meta = {
  title: 'Patterns/Motion',
  parameters: { layout: 'padded' },
  decorators: [NewLook],
} satisfies Meta

export default meta
type Story = StoryObj<typeof meta>

const surface: CSSProperties = {
  background: 'var(--ds-surface)',
  border: '1px solid var(--ds-border)',
  borderRadius: 16,
  padding: '14px 16px',
  color: 'var(--ds-text-secondary)',
  fontSize: 14,
}

const button: CSSProperties = {
  font: 'inherit',
  fontSize: 13,
  padding: '6px 12px',
  borderRadius: 999,
  border: '1px solid var(--ds-border)',
  background: 'var(--ds-surface)',
  color: 'var(--ds-text-primary)',
}

function Stage({ children }: { children: ReactNode }) {
  return <div style={{ display: 'grid', gap: 20, maxWidth: 560 }}>{children}</div>
}

function Composer({ working }: { working: boolean }) {
  return (
    <AiBeam active={working}>
      <div style={{ ...surface, display: 'flex', alignItems: 'center', gap: 10 }}>
        {working ? <ThinkingOrb size={20} /> : null}
        {working ? 'Agnes is working on it…' : 'Ask Agnes anything'}
      </div>
    </AiBeam>
  )
}

export const Beam: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'AiBeam means "Agnes is working on this": the composer while she answers, a card being generated, a running agent. One beam per screen; a second one waits its turn.',
      },
    },
  },
  render: function BeamStory() {
    const [working, setWorking] = useState(true)
    return (
      <Stage>
        <Composer working={working} />
        <AiBeam active>
          <div style={surface}>
            Second beam on the same screen stays dark until the first stops.
          </div>
        </AiBeam>
        <button type="button" style={button} onClick={() => setWorking((w) => !w)}>
          {working ? 'Finish answer' : 'Ask again'}
        </button>
      </Stage>
    )
  },
}

export const QuietPreparation: Story = {
  render: () => (
    <Stage>
      <AiBeam active quiet radius={26}>
        <div style={{ ...surface, borderRadius: 26 }}>Ask a question…</div>
      </AiBeam>
    </Stage>
  ),
}

export const Thinking: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'ThinkingOrb replaces the spinner and the "…" wherever Agnes is thinking. Each moment has its own motion and a spoken name.',
      },
    },
  },
  render: () => (
    <Stage>
      {(['thinking', 'searching', 'writing', 'listening', 'connecting'] as const).map((moment) => (
        <div key={moment} style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
          <ThinkingOrb moment={moment} size={20} />
          <ThinkingOrb moment={moment} size={32} />
          <ThinkingOrb moment={moment} size={64} />
          <span style={{ color: 'var(--ds-text-secondary)', fontSize: 13 }}>{moment}</span>
        </div>
      ))}
    </Stage>
  ),
}

export const Voice: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'VoiceGlow sits on the voice call: it follows the microphone level while someone speaks and sweeps while Agnes thinks. Here a simulated voice drives it.',
      },
    },
  },
  render: function VoiceStory() {
    const [thinking, setThinking] = useState(false)
    const level = () => {
      const t = performance.now() / 1000
      return 0.2 + 0.7 * Math.abs(Math.sin(t * 1.7)) * Math.abs(Math.sin(t * 5.3))
    }
    return (
      <Stage>
        <VoiceGlow level={level} thinking={thinking} radius={16}>
          <div style={{ ...surface, height: 120, display: 'grid', placeItems: 'center' }}>
            {thinking ? 'Agnes is thinking' : 'Listening…'}
          </div>
        </VoiceGlow>
        <button type="button" style={button} onClick={() => setThinking((v) => !v)}>
          {thinking ? 'Speak again' : 'Stop speaking'}
        </button>
      </Stage>
    )
  },
}

export const LivingAvatar: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'useAvatarLife gives the glass bots their reactions: a hop when a run starts, a blink when it finishes, a flinch when it fails, a doze after a quiet spell, and a glance toward the newest message.',
      },
    },
  },
  render: function LivingAvatarStory() {
    const [running, setRunning] = useState(false)
    const [outcome, setOutcome] = useState<'success' | 'error' | null>(null)
    const [messages, setMessages] = useState(0)
    const latest = useRef<HTMLDivElement>(null)
    const life = useAvatarLife({
      running,
      outcome,
      lookAt: latest,
      lookKey: messages || undefined,
      dozeAfterMs: 6000,
    })
    const finish = (result: 'success' | 'error') => {
      setRunning(false)
      setOutcome(result)
    }
    return (
      <Stage>
        <div style={{ display: 'flex', alignItems: 'center', gap: 24 }}>
          <span ref={life.ref} className={life.className}>
            <AgentAvatar seed="weekly-revenue" size={64} state={running ? 'working' : 'idle'} />
          </span>
          <div ref={latest} style={{ ...surface, marginLeft: 'auto' }}>
            {messages ? `Message ${messages}` : 'No messages yet'}
          </div>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            type="button"
            style={button}
            onClick={() => {
              setOutcome(null)
              setRunning(true)
            }}
          >
            Start run
          </button>
          <button type="button" style={button} onClick={() => finish('success')}>
            Finish
          </button>
          <button type="button" style={button} onClick={() => finish('error')}>
            Fail
          </button>
          <button type="button" style={button} onClick={() => setMessages((n) => n + 1)}>
            New message
          </button>
        </div>
      </Stage>
    )
  },
}

function Landing({ label, palette }: { label: string; palette?: CSSProperties }) {
  const [focused, setFocused] = useState(false)
  const [asking, setAsking] = useState(false)
  return (
    <section
      style={{
        position: 'relative',
        minHeight: 460,
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
        borderRadius: 20,
        overflow: 'hidden',
        display: 'grid',
        justifyItems: 'center',
        alignContent: 'start',
        paddingTop: 72,
        gap: 10,
        ...palette,
      }}
    >
      <Iridescence />
      <span style={{ position: 'relative', fontSize: 13, color: 'var(--ds-text-secondary)' }}>
        {label}
      </span>
      <h1
        style={{
          position: 'relative',
          margin: 0,
          textAlign: 'center',
          fontFamily: 'var(--ds-font-display, inherit)',
          fontSize: 52,
          lineHeight: 1.05,
          letterSpacing: '-0.03em',
          fontWeight: 600,
          color: 'var(--ds-text-primary)',
        }}
      >
        Good afternoon,
        <br />
        Dana.
      </h1>
      <p style={{ position: 'relative', margin: 0, color: 'var(--ds-text-secondary)' }}>
        5 things need you. Your agents sent 2 reports this week.
      </p>
      <div style={{ position: 'relative', width: 'min(620px, 88%)', marginTop: 18 }}>
        <AiBeam active={asking} ready={focused} radius={999}>
          <input
            aria-label="Ask Agnes"
            placeholder="Ask anything… (Enter toggles working)"
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') setAsking((v) => !v)
            }}
            style={{
              width: '100%',
              boxSizing: 'border-box',
              font: 'inherit',
              fontSize: 15,
              padding: '15px 22px',
              borderRadius: 999,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              color: 'var(--ds-text-primary)',
              outline: 'none',
              boxShadow: 'var(--ds-shadow-md)',
            }}
          />
        </AiBeam>
      </div>
    </section>
  )
}

export const LandingIridescence: Story = {
  parameters: {
    layout: 'padded',
    docs: {
      description: {
        story:
          'Iridescence is the liquid surface behind a landing hero; it stirs gently under the cursor. It takes the instance accent tokens, never a logo, so every instance gets its own colours. The ask bar shows the ready ring while it has focus and the beam while Agnes is working.',
      },
    },
  },
  render: () => (
    <div style={{ display: 'grid', gap: 24 }}>
      <Landing
        label="Agnes colours"
        palette={
          {
            '--ai-light-a': '#2f6bff',
            '--ai-light-b': '#8a5cff',
            '--ai-light-c': '#5ab8ff',
          } as CSSProperties
        }
      />
      <Landing
        label="An instance with a teal and amber brand"
        palette={
          {
            '--ai-light-a': '#0f9f8f',
            '--ai-light-b': '#f2a93b',
            '--ai-light-c': '#57c7b8',
          } as CSSProperties
        }
      />
    </div>
  ),
}
