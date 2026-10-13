import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import {
  BuilderItem,
  BuilderSection,
  BuilderShell,
  useBuilderConversation,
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

function Demo({ failing = false, engine = 'model' }: { failing?: boolean; engine?: string }) {
  const [draft, setDraft] = useState<Draft>({ name: '', description: '' })
  const conversation = useBuilderConversation<Draft, Partial<Draft>>({
    draft,
    send: (request) => reply(request, failing, engine),
    onPatch: (patch) => setDraft((current) => ({ ...current, ...patch })),
    suggestions: ['A model of our orders'],
  })
  return (
    <BuilderShell
      header={{
        title: 'New semantic model',
        back: { href: '/semantic-layer', label: 'Semantic layer' },
      }}
      conversation={conversation}
      intro="Tell me what the model should answer, and I will fill in the draft on the right."
      configLabel="Configuration"
      configHint="what the model describes, editable by hand"
      config={
        <>
          <BuilderSection number={1} title="Model" summary={draft.name || 'Not named yet'}>
            <pre>{JSON.stringify(draft, null, 2)}</pre>
          </BuilderSection>
          <BuilderSection number={2} title="Datasets" summary="1 dataset">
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

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 360 }}>
        <Story />
      </div>
    ),
  ],
}
