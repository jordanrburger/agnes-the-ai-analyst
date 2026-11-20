import { Button } from '@keboola/design'
import {
  AppWindow,
  ChartColumn,
  Copy,
  Download,
  FileSearch,
  FileText,
  Pin,
} from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { BarChart } from '@keboola/design/charts'
import { ChatCaption, ChatFigure, ChatKeyNumber, ChatThingList } from './ChatBlocks'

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
