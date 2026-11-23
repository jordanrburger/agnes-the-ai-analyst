import { Button } from '@keboola/design'
import {
  AppWindow,
  CalendarDays,
  Columns3,
  Gauge,
  History,
  ListChecks,
  Table2,
  ChartColumn,
  Copy,
  Download,
  FileSearch,
  FileText,
  Pin,
} from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { BarChart } from '@keboola/design/charts'
import { useState } from 'react'
import {
  ChatCaption,
  ChatChecklist,
  ChatCompare,
  ChatFigure,
  ChatFlowSteps,
  ChatKeyNumber,
  ChatMetrics,
  ChatProgressList,
  ChatSchedule,
  ChatThingList,
  ChatTimeline,
  ChatView,
  ChatViewBar,
  ChatViewControl,
  ChatViewEmpty,
  ChatViewFrame,
  ChatViewNote,
  ChatViewTable,
} from './ChatBlocks'

const meta = {
  title: 'Patterns/ChatBlocks',
  component: ChatCaption,
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 720 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof ChatCaption>

export default meta
type Story = StoryObj<typeof meta>

export const Caption: Story = {
  args: {
    icon: <ChartColumn />,
    title: 'Revenue per month',
    meta: 'Jul to Sep',
    actions: (
      <Button variant="invisible" size="icon-xs" aria-label="Copy">
        <Copy aria-hidden />
      </Button>
    ),
  },
}

export const KeyNumber: Story = {
  args: { title: '' },
  render: () => (
    <ChatKeyNumber
      label="Active sessions: 42"
      value="42"
      caption={
        <ChatCaption
          icon={<ChartColumn />}
          title="Active sessions"
          meta="From chat sessions"
          actions={
            <Button variant="invisible" size="icon-xs" aria-label="Pin to Home">
              <Pin aria-hidden />
            </Button>
          }
        />
      }
    />
  ),
}

export const KeyNumberWithUnit: Story = {
  args: { title: '' },
  render: () => (
    <ChatKeyNumber
      label="Revenue this quarter: CZK 4,213,500"
      value="4.2M"
      unit="CZK"
      caption={
        <ChatCaption icon={<ChartColumn />} title="Revenue this quarter" meta="From orders" />
      }
    />
  ),
}

export const Files: Story = {
  args: { title: '' },
  render: () => (
    <ChatThingList
      label="2 files"
      caption={<ChatCaption icon={<FileText />} title="2 files" meta="Made in this answer" />}
      items={[
        {
          key: 'deck',
          kind: 'PPTX',
          tone: 'slides',
          name: 'deck.pptx',
          meta: 'PowerPoint · 27 KB',
          actions: (
            <Button variant="secondary" size="small">
              <Download aria-hidden size={13} />
              Download
            </Button>
          ),
        },
        {
          key: 'report',
          kind: 'DOCX',
          tone: 'doc',
          name: 'report.docx',
          meta: 'Word document · 29 KB',
          actions: (
            <Button variant="secondary" size="small">
              <Download aria-hidden size={13} />
              Download
            </Button>
          ),
        },
        {
          key: 'app',
          kind: <AppWindow />,
          tone: 'app',
          name: 'ARR trends',
          meta: 'Data app',
          actions: (
            <Button variant="secondary" size="small">
              Open app
            </Button>
          ),
        },
      ]}
    />
  ),
}

export const Documents: Story = {
  args: { title: '' },
  render: () => (
    <ChatThingList
      label="2 documents"
      caption={
        <ChatCaption
          icon={<FileSearch />}
          title="2 matching files"
          actions={
            <Button variant="invisible" size="small">
              <Copy aria-hidden size={13} />
              Copy 2 links
            </Button>
          }
        />
      }
      items={[
        {
          key: 'acme',
          kind: 'DOCX',
          tone: 'doc',
          name: 'Acme_Technology_Diligence_SOW_v6_signed.docx',
          snippet: "The scope covers technology due diligence of the target's IT organization.",
        },
        {
          key: 'globex',
          kind: 'PDF',
          tone: 'pdf',
          name: 'Globex_SOW_Sell-side_Tech_Assessment.pdf',
          hint: 'Matched by name only',
        },
      ]}
    />
  ),
}

export const Figure: Story = {
  args: { title: '' },
  render: () => (
    <ChatFigure
      label="Revenue per month"
      caption={
        <ChatCaption icon={<ChartColumn />} title="Revenue per month" meta="Month · 3 points" />
      }
    >
      <BarChart
        data={[
          { month: 'Jul', revenue: 120 },
          { month: 'Aug', revenue: 90 },
          { month: 'Sep', revenue: 150 },
        ]}
        xKey="month"
        series={[{ dataKey: 'revenue', name: 'Revenue' }]}
        height={240}
      />
    </ChatFigure>
  ),
}

export const ViewMetrics: Story = {
  args: { title: '' },
  render: () => (
    <ChatView label="Revenue" title="Revenue, July to October">
      <ChatMetrics
        label="Key numbers"
        items={[
          {
            key: '1',
            label: 'Revenue in October',
            value: '1.04M',
            unit: 'CZK',
            change: '+3.4% vs Sep',
          },
          { key: '2', label: 'Orders in October', value: '4,016', change: '+1.6% vs Sep' },
          { key: '3', label: 'Average order', value: '258', unit: 'CZK', basis: 'Calculated' },
          {
            key: '4',
            label: 'November forecast',
            value: '1.09M',
            unit: 'CZK',
            basis: 'Estimate',
            note: 'Straight-line from the last 4 months',
          },
        ]}
      />
    </ChatView>
  ),
}

function ChecklistStory() {
  const [done, setDone] = useState<string[]>(['a'])
  const items = [
    { id: 'a', label: 'Pull October revenue and churn numbers', meta: 'Mon' },
    { id: 'b', label: 'Draft the board update', meta: 'Mon' },
    { id: 'c', label: 'Send the board update', meta: 'Thu' },
  ]
  return (
    <ChatChecklist
      label="Before Thursday"
      caption={
        <ChatCaption
          icon={<ListChecks />}
          title="Before Thursday"
          meta={`${done.length} of 3 done`}
        />
      }
      items={items.map((item) => ({ ...item, done: done.includes(item.id) }))}
      onToggle={(id, on) => setDone((was) => (on ? [...was, id] : was.filter((x) => x !== id)))}
      footer="Ticks stay in this chat on this device. They don't change any record."
    />
  )
}

export const ViewChecklist: Story = { args: { title: '' }, render: () => <ChecklistStory /> }

function ScheduleStory() {
  const [day, setDay] = useState('mon')
  return (
    <ChatSchedule
      label="Calendar"
      caption={<ChatCaption icon={<CalendarDays />} title="Calendar" meta="4 items" />}
      days={[
        {
          key: 'mon',
          weekday: 'Mon',
          day: '23',
          full: 'Monday, 23 November',
          count: 2,
          today: true,
        },
        { key: 'tue', weekday: 'Tue', day: '24', full: 'Tuesday, 24 November', count: 2 },
        { key: 'wed', weekday: 'Wed', day: '25', full: 'Wednesday, 25 November', count: 0 },
      ]}
      selected={day}
      onSelect={setDay}
      entries={
        day === 'mon'
          ? [
              { key: '1', time: '09:30', title: 'Pipeline review with Sales', tag: 'Meeting' },
              { key: '2', time: '13:00', title: 'Write the Q4 board update draft', tag: 'Focus' },
            ]
          : day === 'tue'
            ? [
                {
                  key: '3',
                  time: '10:00',
                  title: 'Customer onboarding call',
                  detail: 'Bring the data access checklist.',
                },
              ]
            : []
      }
      empty="Nothing planned for this day."
    />
  )
}

export const ViewSchedule: Story = { args: { title: '' }, render: () => <ScheduleStory /> }

function CompareStory() {
  const [picked, setPicked] = useState<string | null>(null)
  return (
    <ChatCompare
      label="Where to host the churn dashboard"
      caption={<ChatCaption icon={<Columns3 />} title="Comparison" meta="2 options" />}
      criteria={['Setup time', 'Monthly cost']}
      options={[
        {
          id: 'a',
          name: 'Agnes artifact',
          plainName: 'Agnes artifact',
          recommended: true,
          summary: 'A shared page in Agnes.',
          values: ['About 10 minutes', 'Included'],
          pros: ['Lives next to the data'],
          cons: ['Simpler charts'],
        },
        {
          id: 'b',
          name: 'Data app',
          plainName: 'Data app',
          summary: 'A small Streamlit app.',
          values: ['Half a day', 'Compute time'],
          pros: ['Live data'],
          cons: ['Needs maintenance'],
        },
      ]}
      selected={picked}
      onSelect={setPicked}
      footer={<span>{picked ? 'Picked' : 'Pick an option to continue'}</span>}
    />
  )
}

export const ViewCompare: Story = { args: { title: '' }, render: () => <CompareStory /> }

export const ViewTimelineAndProgress: Story = {
  args: { title: '' },
  render: () => (
    <ChatView label="Weekly revenue digest" title="Weekly revenue digest, last runs">
      <ChatProgressList
        label="This month"
        caption={<ChatCaption icon={<Gauge />} title="This month" />}
        items={[
          { key: '1', label: 'Runs finished', percent: 85, shown: '17 of 20', tone: 'default' },
          {
            key: '2',
            label: 'Answers people opened',
            percent: 54,
            shown: '54%',
            tone: 'warning',
            note: 'Down from 71% last month',
          },
        ]}
      />
      <ChatTimeline
        label="Recent runs"
        caption={<ChatCaption icon={<History />} title="Recent runs" />}
        items={[
          {
            key: '1',
            when: 'Today 07:00',
            title: 'Running: reading October orders',
            state: 'current',
          },
          {
            key: '2',
            when: 'Wed 07:00',
            title: 'Failed: BigQuery quota reached',
            state: 'failed',
            detail: 'The scan cap of 5 GiB was hit on the sessions table.',
          },
          { key: '3', when: 'Tue 07:00', title: 'Sent the digest to #revenue', state: 'done' },
          { key: '4', when: 'Mon 07:00', title: 'Skipped: public holiday', state: 'skipped' },
        ]}
      />
      <ChatFlowSteps
        label="Fix the quota"
        current={1}
        items={[
          { key: '1', title: 'Narrow the sessions query to 30 days' },
          { key: '2', title: 'Re-run the digest', detail: 'Uses about 1.2 GiB.' },
          { key: '3', title: 'Watch Thursday’s run' },
        ]}
      />
    </ChatView>
  ),
}

export const ViewTable: Story = {
  args: { title: '' },
  render: () => (
    <ChatView label="Renewals">
      <ChatViewBar>
        <ChatViewControl label="Owner">
          <Button variant="secondary" size="small">
            Jana
          </Button>
        </ChatViewControl>
      </ChatViewBar>
      <ChatViewTable
        label="Renewals"
        caption={<ChatCaption icon={<Table2 />} title="Renewals" meta="3 of 12 rows" />}
        columns={[
          { key: 'account', label: 'Account' },
          { key: 'arr', label: 'ARR (EUR)', numeric: true },
        ]}
        rows={[
          { key: '1', cells: ['Lumen Health', '61,000'] },
          { key: '2', cells: ['Northwind Foods', '48,000'] },
          { key: '3', cells: ['Atlas Retail', '32,000'] },
        ]}
        sort={{ key: 'arr', dir: 'desc' }}
        onSort={() => undefined}
      />
      <ChatViewEmpty>Nothing matches.</ChatViewEmpty>
    </ChatView>
  ),
}

export const ViewFrame: Story = {
  args: { title: '' },
  render: () => (
    <ChatViewFrame
      label="Frame"
      caption={
        <ChatCaption
          icon={<Table2 />}
          title="Any data block"
          meta="caption, toolbar, body, footer"
        />
      }
      footer="1–10 of 48"
    >
      <ChatViewEmpty>No rows match.</ChatViewEmpty>
    </ChatViewFrame>
  ),
}

export const ViewNote: Story = {
  args: { title: '' },
  render: () => (
    <ChatViewNote>
      Health comes from the CRM’s last account review. Unknown means nobody reviewed it this
      quarter.
    </ChatViewNote>
  ),
}
