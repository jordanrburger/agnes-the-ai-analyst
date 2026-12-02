import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { useState } from 'react'
import {
  BuilderItem,
  BuilderLink,
  BuilderSection,
  BuilderShell,
  useBuilderConversation,
  type BuilderMessage,
  type BuilderTurnRequest,
} from './BuilderShell'

interface Draft {
  name: string
  description: string
}

const SLOTS = [
  { key: 'name', label: 'Name' },
  { key: 'description', label: 'Description' },
]

function reply(request: BuilderTurnRequest<Draft>, failing: boolean, engine: string) {
  return new Promise<{
    reply: string
    patch: Partial<Draft>
    suggestions: string[]
    engine: string
    slots: { key: string; label: string; known: boolean }[]
  }>((resolve, reject) => {
    setTimeout(() => {
      if (failing) {
        reject(new Error('The model did not answer. Try again in a moment.'))
        return
      }
      const draft = { ...request.draft, name: request.draft.name || request.message }
      resolve({
        reply: `Named it **${draft.name}**. What should it describe?`,
        patch: { name: draft.name },
        suggestions: ['Monthly revenue by region', 'Active users per week'],
        engine,
        slots: SLOTS.map((slot) => ({ ...slot, known: Boolean(draft[slot.key as keyof Draft]) })),
      })
    }, 600)
  })
}

const PACKAGES = [
  'Sales',
  'Finance',
  'Marketing',
  'Support',
  'Product',
  'People',
  'Operations',
].map((name, index) => ({ value: `pkg-${index}`, label: name }))

function wait<T>(value: T, failing = false) {
  return new Promise<T>((resolve, reject) =>
    setTimeout(
      () => (failing ? reject(new Error('Could not link that package.')) : resolve(value)),
      500,
    ),
  )
}

function Demo({
  failing = false,
  engine = 'model',
  blocked = false,
  saved = false,
  packages = PACKAGES,
  streaming = false,
  restored = [],
}: {
  restored?: BuilderMessage[]
  streaming?: boolean
  failing?: boolean
  engine?: string
  blocked?: boolean
  saved?: boolean
  packages?: { value: string; label: string }[]
}) {
  const [draft, setDraft] = useState<Draft>({ name: '', description: '' })
  const conversation = useBuilderConversation<Draft, Partial<Draft>>({
    draft,
    send: (request, _signal, stream) =>
      streaming
        ? new Promise((resolve, reject) => {
            stream(`Naming it **${request.draft.name || request.message}**`)
            setTimeout(() => reply(request, failing, engine).then(resolve, reject), 1500)
          })
        : reply(request, failing, engine),
    onPatch: (patch) => setDraft((current) => ({ ...current, ...patch })),
    suggestions: ['A model of our orders'],
    initialMessages: restored,
  })
  return (
    <BuilderShell
      header={{
        title: 'New semantic model',
        back: { href: '/semantic-layer', label: 'Semantic layer' },
      }}
      conversation={conversation}
      blocked={
        blocked
          ? {
              message:
                'Authoring a semantic model files it for review, and the review queue is switched off on this instance. Ask an admin to turn Studio on, or to author the model for you.',
              action: { label: 'Back to the semantic layer', href: '/semantic-layer' },
            }
          : undefined
      }
      intro="Tell me what the model should answer, and I will fill in the draft on the right."
      configLabel="Configuration"
      configHint="what the model describes, editable by hand"
      config={
        <>
          {saved && (
            <BuilderLink
              subject="orders"
              label="Link to a Data Package"
              choiceLabel="Data Package"
              empty="No Data Packages exist yet."
              loadError="Could not load Data Packages."
              load={() => wait(packages)}
              link={(value) =>
                wait(
                  `Linked to ${packages.find((option) => option.value === value)?.label} — visible to everyone that package is granted to.`,
                  failing,
                )
              }
            />
          )}
          <BuilderSection number={1} title="Model" summary={draft.name || 'Not named yet'}>
            <pre>{JSON.stringify(draft, null, 2)}</pre>
          </BuilderSection>
          <BuilderSection number={2} title="Datasets" note="what it reads" summary="1 dataset">
            <BuilderItem title="Dataset 1">
              <p>orders</p>
            </BuilderItem>
          </BuilderSection>
        </>
      }
      dirty={Boolean(draft.name)}
    />
  )
}

const meta = {
  title: 'Patterns/BuilderShell',
  component: Demo,
} satisfies Meta<typeof Demo>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const StubEngine: Story = { args: { engine: 'stub' } }

export const Failing: Story = { args: { failing: true } }

export const Streaming: Story = { args: { streaming: true } }

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 360 }}>
        <Story />
      </div>
    ),
  ],
}

export const Blocked: Story = { args: { blocked: true } }

export const RestoredConversation: Story = {
  args: {
    restored: [
      { role: 'user', text: 'A model of our orders' },
      { role: 'assistant', text: 'Naming it **orders**. Which tables should it read?' },
    ],
  },
}

export const LinkAfterSave: Story = { args: { saved: true } }

export const LinkWithNothingToLinkTo: Story = { args: { saved: true, packages: [] } }

function PreviewDemo() {
  const [chosen, setChosen] = useState(['Orders dashboard'])
  return (
    <BuilderShell
      header={{ title: 'Linked apps', back: { href: '/admin', label: 'Admin' } }}
      preview={{
        label: 'Library preview',
        hint: 'what the granted groups will see',
        children: (
          <BuilderSection number={1} title="Apps" summary={`${chosen.length} chosen`}>
            {chosen.map((name) => (
              <BuilderItem key={name} title={name}>
                <p>Opens in a new tab</p>
              </BuilderItem>
            ))}
          </BuilderSection>
        ),
      }}
      configLabel="Configuration"
      configHint="which server, which apps, who sees them"
      config={
        <BuilderSection number={1} title="Apps" summary="2 listed">
          {['Orders dashboard', 'Churn explorer'].map((name) => (
            <BuilderItem key={name} title={name}>
              <Button
                variant="secondary"
                onClick={() =>
                  setChosen((current) =>
                    current.includes(name) ? current.filter((n) => n !== name) : [...current, name],
                  )
                }
              >
                {chosen.includes(name) ? 'On' : 'Off'}
              </Button>
            </BuilderItem>
          ))}
        </BuilderSection>
      }
    />
  )
}

export const Preview: StoryObj<typeof PreviewDemo> = { render: () => <PreviewDemo /> }

function ChatDemo() {
  return (
    <BuilderShell
      header={{ title: 'Weekly report', back: { href: '/workflows', label: 'Workflows' } }}
      chatLabel="Designer chat"
      chat={
        <iframe
          title="Designer chat"
          srcDoc="<p style='font-family:sans-serif;padding:16px'>The page's own conversation runs here.</p>"
          style={{ border: 0, width: '100%', height: '100%', display: 'block' }}
        />
      }
      configLabel="Diagram"
      configHint="drawn from the saved version"
      config={
        <BuilderSection number={1} title="Steps" summary="2 steps">
          <BuilderItem title="Read issues">
            <p>Every Monday</p>
          </BuilderItem>
        </BuilderSection>
      }
    />
  )
}

export const PageSuppliedChat: StoryObj<typeof ChatDemo> = { render: () => <ChatDemo /> }

function SettingsOnlyDemo() {
  return (
    <BuilderShell
      header={{
        title: 'Brain',
        subtitle: 'Advanced settings',
        back: { href: '/agents?open=a1', label: 'Back to Brain’s chat' },
      }}
      settingsOnly
      configLabel="Advanced settings"
      configHint="changes save as you make them"
      config={
        <>
          <BuilderSection number={1} title="Identity" summary="Brain · concise">
            <p>Tone, greeting and the address scripts use.</p>
          </BuilderSection>
          <BuilderSection number={2} title="Schedules" summary="0 running · 2 paused">
            <p>When it runs on its own.</p>
          </BuilderSection>
          <BuilderSection number={3} title="Triggers" summary="None yet">
            <p>When something happens.</p>
          </BuilderSection>
        </>
      }
    />
  )
}

export const SettingsOnly: StoryObj<typeof SettingsOnlyDemo> = {
  render: () => <SettingsOnlyDemo />,
}
