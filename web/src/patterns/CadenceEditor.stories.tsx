import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { CadenceEditor } from './CadenceEditor'
import { cadenceWords, makeCadence, type Cadence } from './cadence'

const meta = {
  title: 'Patterns/CadenceEditor',
  component: CadenceEditor,
  parameters: {
    docs: {
      description: {
        component:
          'When something runs on its own: every day, weekdays, chosen days or monthly at a time, every few hours, after the previous run (when the feature offers it, `kinds`), or a custom expression. The editor holds a structured `Cadence`; the feature turns it into its own schedule text and back, and passes what it cannot show as Custom with the text as written. The feature also writes the words under the controls (`preview`) and the help for Custom, because only it knows its formats. Without `zonePicker` the time is in the reader’s zone and `zone` names it; with `zonePicker` a Time zone field follows (a filterable list of IANA names). `nextRuns` lists the next starts in the reader’s own clock. The agent builder and the workflow editor both use it.',
      },
    },
  },
  args: {
    cadence: makeCadence({}),
    custom: '',
    zone: 'Europe/Prague',
    disabled: false,
    preview: '',
    customHelp: '',
    onCadence: () => {},
    onCustom: () => {},
  },
} satisfies Meta<typeof CadenceEditor>

export default meta
type Story = StoryObj<typeof meta>

const NOW = new Date(2026, 10, 23, 10, 0)

function nextRunsOf(cadence: Cadence): Date[] {
  if (cadence.kind === 'hourly' || cadence.kind === 'after' || cadence.kind === 'custom') return []
  const [h, m] = cadence.time.split(':').map(Number)
  return [1, 2, 3].map((day) => new Date(2026, 10, 23 + day, h ?? 0, m ?? 0))
}

function Agent() {
  const [cadence, setCadence] = useState(makeCadence({ kind: 'weekdays', time: '07:00' }))
  const [custom, setCustom] = useState('')
  return (
    <CadenceEditor
      cadence={cadence}
      custom={custom}
      zone="Europe/Prague"
      now={NOW}
      disabled={false}
      preview={`${cadenceWords(cadence)} (Europe/Prague). It keeps this time after daylight-saving changes.`}
      customHelp="Formats: every 30m, daily 07:00 or cron 0 7 * * 1-5."
      onCadence={setCadence}
      onCustom={setCustom}
    />
  )
}

function Workflow() {
  const [cadence, setCadence] = useState(makeCadence({ kind: 'weekdays', time: '07:00' }))
  const [custom, setCustom] = useState('cron */20 8-17 * * 1-5')
  const [zone, setZone] = useState('Europe/Prague')
  return (
    <CadenceEditor
      cadence={cadence}
      custom={custom}
      zone={zone}
      now={NOW}
      disabled={false}
      kinds={['daily', 'weekdays', 'days', 'monthly', 'hourly', 'after', 'custom']}
      afterMin={15}
      zonePicker={{ value: zone, onChange: setZone }}
      nextRuns={nextRunsOf(cadence)}
      preview={`${cadenceWords(cadence)}.`}
      customHelp="every 30m, every 3h, after 30m, or cron 0 8 * * 1-5."
      onCadence={setCadence}
      onCustom={setCustom}
    />
  )
}

export const AgentSchedule: Story = { render: () => <Agent /> }

export const WorkflowSchedule: Story = { render: () => <Workflow /> }

export const Custom: Story = {
  render: () => (
    <CadenceEditor
      cadence={makeCadence({ kind: 'custom' })}
      custom="cron */20 8-17 * * 1-5"
      zone="UTC"
      now={NOW}
      disabled={false}
      zonePicker={{ value: 'UTC', onChange: () => {} }}
      preview=""
      customHelp="Written as cron, with the word cron first."
      onCadence={() => {}}
      onCustom={() => {}}
    />
  ),
}
