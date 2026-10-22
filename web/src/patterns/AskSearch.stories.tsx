import type { Meta, StoryObj } from '@storybook/react-vite'
import { SearchInput } from '@keboola/design'
import { useState } from 'react'
import { AskSearchField, AskSearchHint, useAskSearch } from './AskSearch'

const vocabulary = {
  kinds: { deck: 'deck', report: 'report', app: 'app' },
  people: [{ id: 'u-dana', name: 'Dana Novak' }],
  scopes: { mine: 'my', shared: 'sent' },
}

function Demo() {
  const [value, setValue] = useState('decks shared with me last month about revenue')
  const [applied, setApplied] = useState('')
  const ask = {
    vocabulary,
    apply: (intent: { kinds: string[] }) => setApplied(intent.kinds.join(', ')),
  }
  const state = useAskSearch(value, ask, setValue)
  return (
    <div style={{ maxWidth: 720 }}>
      <AskSearchField ready={state.ready} onKeyDownCapture={state.onKeyDownCapture}>
        <SearchInput
          type="search"
          sizing="medium"
          aria-label="Ask or search"
          value={value}
          disableDebounce
          onValueChange={setValue}
        />
      </AskSearchField>
      {state.ready && state.intent && (
        <AskSearchHint intent={state.intent} vocabulary={vocabulary} onApply={state.run} />
      )}
      {applied && <p>Applied kinds: {applied}</p>}
    </div>
  )
}

const meta = {
  title: 'Patterns/AskSearch',
  component: AskSearchHint,
} satisfies Meta<typeof AskSearchHint>

export default meta
type Story = StoryObj<typeof meta>

export const Understood: Story = {
  args: {
    intent: { kinds: [], people: [], scope: null, sinceDays: null, text: '' },
    vocabulary,
    onApply: () => {},
  },
  render: () => <Demo />,
}
