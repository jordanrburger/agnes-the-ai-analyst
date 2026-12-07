import type { Meta, StoryObj } from '@storybook/react-vite'
import type { ReactNode } from 'react'
import { KindTile } from './KindTile'
import { ActorHeader } from './ActorHeader'
import { StatusMark } from './StatusMark'
import { STATUS_WORDS, type StatusTone } from './statusWords'

const TONES = Object.keys(STATUS_WORDS) as StatusTone[]

const meta = {
  title: 'Patterns/StatusMark',
  component: StatusMark,
  parameters: { layout: 'padded' },
  args: { tone: 'running' },
} satisfies Meta<typeof StatusMark>

export default meta
type Story = StoryObj<typeof meta>

export const Playground: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'One tone: the mark is decoration, the word is what everyone reads. Problems are a triangle or an octagon; the rest is the word in its colour.',
      },
    },
  },
}

export const EveryTone: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Every tone in the word form (both sizes), `compact` (the mark in its 16px box, the word as tooltip) and `bare` (the decorative mark alone). Switch the theme in the toolbar to see light and dark.',
      },
    },
  },
  render: () => (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'auto auto auto auto auto',
        alignItems: 'center',
        gap: '12px 32px',
        justifyContent: 'start',
      }}
    >
      <span />
      <b className="tw:text-xs">Word</b>
      <b className="tw:text-xs">Word, md</b>
      <b className="tw:text-xs">Compact</b>
      <b className="tw:text-xs">Bare</b>
      {TONES.map((tone) => (
        <div key={tone} style={{ display: 'contents' }}>
          <code className="tw:text-muted-foreground tw:text-xs">{tone}</code>
          <span>
            <StatusMark tone={tone} />
          </span>
          <span className="tw:text-sm tw:font-medium">
            <StatusMark tone={tone} size="md" />
          </span>
          <span>
            <StatusMark tone={tone} compact />
          </span>
          <span>
            <StatusMark tone={tone} bare />
          </span>
        </div>
      ))}
    </div>
  ),
}

const RULE_LINES = [
  ['One meaning, one word, one mark, one colour', 'A status looks the same on every page.'],
  ['Failed', 'Red octagon, the word "Failed".'],
  [
    'Needs you',
    'Amber triangle, the word "Needs you". The question or approval is the headline, never the status word.',
  ],
  [
    'Running',
    'Blue spinner, the word "Running"; "Queued" keeps the tone. Still under reduced motion.',
  ],
  [
    'Found something',
    'A small neutral dot. A finished run with a report says this; unknown reports too.',
  ],
  ['Nothing new', 'No mark, and the row reads muted.'],
  ['Everything else', 'Grey: Ready, Paused, Stopped, Draft, Hasn’t run yet, Unavailable.'],
  [
    'Never draw it yourself',
    'Use StatusMark and runStatus; a guard rejects status glyph imports outside the patterns.',
  ],
]

function StatusRules(): ReactNode {
  return (
    <div className="detail-page" data-variant="showcase" style={{ maxWidth: 960 }}>
      <div className="detail-page__main">
        <section className="detail-page__open">
          <div className="detail-page__open-head">
            <h3 className="detail-page__open-title">Rules</h3>
          </div>
          <div className="detail-page__open-body">
            <ol>
              {RULE_LINES.map(([name, text]) => (
                <li key={name}>
                  <b>{name}.</b> {text}
                </li>
              ))}
            </ol>
          </div>
        </section>
      </div>
    </div>
  )
}

export const Rules: Story = {
  render: () => <StatusRules />,
  parameters: { sheet: true },
}

export const QuietInAList: Story = {
  parameters: {
    docs: {
      description: {
        story:
          "`quiet` in a list: settled states (ready, done, hasn't run yet, stopped) draw nothing, so only what is worth noticing shows.",
      },
    },
  },
  render: () => (
    <ul className="tw:m-0 tw:flex tw:max-w-md tw:list-none tw:flex-col tw:gap-3 tw:p-0">
      {(
        [
          ['Weekly pipeline digest', 'needs-you'],
          ['Monthly close checker', 'failed'],
          ['Churn watch', 'running'],
          ['Board pack builder', 'ready'],
          ['Quarterly forecast', 'draft'],
          ['Partner deal-desk', 'unavailable'],
        ] as const
      ).map(([name, tone]) => (
        <li key={name} className="tw:flex tw:items-center tw:justify-between tw:gap-4 tw:text-sm">
          <span className="tw:font-semibold">{name}</span>
          <span className="tw:text-muted-foreground tw:text-xs">
            <StatusMark tone={tone} quiet />
          </span>
        </li>
      ))}
    </ul>
  ),
}

export const BeforeATime: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Agents by their next run: a problem is a small shape before the time (`compact`): a triangle for needs you and running too long, an octagon for failed, the same icons a `Note` uses, so it never depends on colour alone. Its word is the tooltip and the accessible label, and shows beside it while the row has keyboard focus; a healthy agent shows just the time.',
      },
    },
  },
  render: () => (
    <ul className="tw:m-0 tw:flex tw:max-w-md tw:list-none tw:flex-col tw:gap-3 tw:p-0">
      {(
        [
          ['Churn early-warning', 'stuck', 'Running 39 h'],
          ['Pipeline digest', 'needs-you', 'Late · 2:30 PM'],
          ['Close-day ledger check', 'failed', 'Fri 5:00 PM'],
          ['Board pack refresh', 'ready', 'Tomorrow 8:00 AM'],
        ] as const
      ).map(([name, tone, when]) => (
        <li key={name} className="tw:flex tw:items-center tw:justify-between tw:gap-4 tw:text-sm">
          <span className="tw:font-medium">{name}</span>
          <span className="tw:text-muted-foreground tw:flex tw:items-center tw:gap-1.5 tw:text-xs">
            <StatusMark tone={tone} quiet compact />
            {when}
          </span>
        </li>
      ))}
    </ul>
  ),
}

export const TwoKindsOfPass: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Two passes on one board, both in the ready tone with their own words: `glyph` draws the check of a right answer, `shield` a shield with a check for a request that was correctly held back. Brain Score marks Right and Refused, as expected this way.',
      },
    },
  },
  render: () => (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <span className="tw:flex tw:gap-6">
        <StatusMark tone="ready" glyph label="Right" />
        <StatusMark tone="ready" shield label="Refused, as expected" />
      </span>
      <span className="tw:flex tw:gap-6">
        <StatusMark tone="ready" glyph compact label="Right" />
        <StatusMark tone="ready" shield compact label="Refused, as expected" />
        <StatusMark tone="ready" glyph bare />
        <StatusMark tone="ready" shield bare />
      </span>
    </div>
  ),
}

export const InAHeader: Story = {
  parameters: {
    docs: {
      description: {
        story:
          "In an actor's header, first on its meta line and only when it is not healthy; a custom word keeps the tone's colour.",
      },
    },
  },
  render: () => (
    <ActorHeader
      face={<KindTile kind="agent" size={44} />}
      glow
      name="Monthly close checker"
      status={{
        tone: 'needs-you',
        label: `${STATUS_WORDS['needs-you']} · ${STATUS_WORDS.running}`,
      }}
      meta={['Yours', 'Shared with Finance']}
    />
  ),
}
