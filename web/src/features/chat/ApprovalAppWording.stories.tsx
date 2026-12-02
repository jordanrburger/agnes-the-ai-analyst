import type { Meta, StoryObj } from '@storybook/react-vite'
import { ApprovalDecisionView } from './ApprovalDecisionView'
import type { ApprovalCard } from './model'

// Previews as the server builds them for app writes whose app declared its approval wording.
const PREVIEWS: Record<string, unknown> = {
  'resolve-close-findings': {
    kind: 'action',
    tool: 'data_app_action_call',
    headline: 'Accept 32 findings for Acme CZ in November 2026 with this reason?',
    destructive: false,
    readable: false,
    artifact_title: null,
    artifact_url: null,
    sentence: [
      {
        text: 'Accept 32 findings for Acme CZ in November 2026 with this reason?',
        strong: true,
      },
    ],
    facts: [
      {
        label: 'Reason',
        value: 'Foreign or private partners, no Czech company ID exists',
      },
      {
        label: 'Accepted by',
        value: 'Jana Doe',
      },
    ],
    allow_label: 'Accept',
    warnings: [],
    refusals: [],
    notes: [
      "Recorded on the month's certification. A blocking finding can't be accepted; it has to be fixed.",
      'Runs in Finance as you.',
    ],
    body: null,
    body_format: null,
    body_truncated: false,
    body_total_chars: null,
    body_label: null,
    markdown_source: null,
    markdown_source_truncated: false,
    markdown_source_total_chars: null,
    queries: [],
    queries_omitted: 0,
  },
  'certify-month': {
    kind: 'action',
    tool: 'data_app_action_call',
    headline: 'Certify November 2026 for Acme Publishing?',
    destructive: false,
    readable: false,
    artifact_title: null,
    artifact_url: null,
    sentence: [
      {
        text: 'Certify November 2026 for Acme Publishing?',
        strong: true,
      },
    ],
    facts: [
      {
        label: 'Data version',
        value: '2272637209f32e86',
      },
      {
        label: 'Signed as',
        value: 'Roman Doe',
      },
    ],
    allow_label: 'Certify',
    warnings: [],
    refusals: [],
    notes: [
      'Certifies the data version you reviewed. If the data changes later, the certification is superseded.',
      'Runs in Finance as you.',
    ],
    body: null,
    body_format: null,
    body_truncated: false,
    body_total_chars: null,
    body_label: null,
    markdown_source: null,
    markdown_source_truncated: false,
    markdown_source_total_chars: null,
    queries: [],
    queries_omitted: 0,
  },
  'add-journal-entry': {
    kind: 'action',
    tool: 'data_app_action_call',
    headline: 'Propose Kč253,000 from account 518200 to 381000 for Acme Group?',
    destructive: false,
    readable: false,
    artifact_title: null,
    artifact_url: null,
    sentence: [
      {
        text: 'Propose Kč253,000 from account 518200 to 381000 for Acme Group?',
        strong: true,
      },
    ],
    facts: [
      {
        label: 'Debit',
        value: '381000',
      },
      {
        label: 'Credit',
        value: '518200',
      },
      {
        label: 'Amount',
        value: 'Kč253,000',
      },
      {
        label: 'Posting date',
        value: '30 Nov 2026',
      },
      {
        label: 'Reason',
        value: 'Insurance paid for 2027 moves to prepaid expenses',
      },
    ],
    allow_label: 'Propose entry',
    warnings: [],
    refusals: [],
    notes: [
      'The app applies its approval policy; it posts only as that policy allows.',
      'Runs in Finance as you.',
    ],
    body: null,
    body_format: null,
    body_truncated: false,
    body_total_chars: null,
    body_label: null,
    markdown_source: null,
    markdown_source_truncated: false,
    markdown_source_total_chars: null,
    queries: [],
    queries_omitted: 0,
  },
}

const card = (action: string): ApprovalCard => ({
  kind: 'approval',
  requestId: action,
  tool: 'mcp__agnes__data_app_action_call',
  command: JSON.stringify({ slug: 'finance', action, parameters: {} }),
  plan: '',
  preview: PREVIEWS[action] as never,
  decision: null,
  sending: false,
})

const meta = {
  title: 'Chat/App write approval',
  component: ApprovalDecisionView,
  args: { card: card('resolve-close-findings'), brand: 'Agnes', onDecide: () => undefined },
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 640, padding: 24 }}>
        <Story />
      </div>
    ),
  ],
} satisfies Meta<typeof ApprovalDecisionView>

export default meta
type Story = StoryObj<typeof meta>

export const AcceptFindings: Story = {}
export const CertifyMonth: Story = { args: { card: card('certify-month') } }
export const ProposeEntry: Story = { args: { card: card('add-journal-entry') } }
