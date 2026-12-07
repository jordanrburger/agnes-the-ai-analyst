import type {
  WorkflowConsent,
  WorkflowDeputies,
  WorkflowListItem,
  WorkflowReadiness,
  WorkflowShow,
} from '../types'

export const OWNER_ID = 'u-owner'
export const LENDER_ID = 'u-lender'
export const WF_ID = 'wf-1'

export const DEFINITION_V2 = {
  workflow: 'support-watch',
  goal: 'Every real problem raised in the Support Desk reaches #support-alerts',
  description: 'Checks the desk every three hours.',
  trigger: { schedule: 'every 3h' },
  bindings: {
    reviewer: { agent: 'support-reviewer' },
    channel: { slack_channel: '#support-alerts' },
    lender: { person: 'lender@example.com' },
  },
  consents: [
    { person: '$bindings.lender', connection: 'Slack', operations: ['slack.post_message'] },
  ],
  do: [
    {
      read: {
        agent: '$bindings.reviewer',
        task: 'Read the new comments and mark the real problems',
        tools: ['linear.read_comments'],
      },
    },
    {
      decide: {
        switch: [
          { when: '$read.output.problem == true', do: [{ ask: { human: '$bindings.lender' } }] },
          { default: 'end' },
        ],
      },
    },
    {
      notify: {
        call: 'slack.post_message',
        input: { channel: '$bindings.channel' },
        approval: 'person',
      },
    },
  ],
}

const YAML_V1 = 'workflow: support-watch\ngoal: Old goal\ndo:\n  - read: {agent: a}\n'
const YAML_V2 = 'workflow: support-watch\ngoal: New goal\ndo:\n  - read: {agent: a}\n'

export const SHOW: WorkflowShow = {
  artifact_id: WF_ID,
  title: 'Support watch',
  artifact_status: 'live',
  owner_user_id: OWNER_ID,
  owner_name: 'Olga Owner',
  owner_email: 'owner@example.com',
  authority_epoch: 1,
  paused: null,
  active_version: 1,
  active_authority_epoch: 1,
  active_activation_id: 'a-1',
  needs_reactivation: false,
  deputy_view: false,
  viewer_is_deputy: false,
  can_manage: true,
  can_test_versions: false,
  instance: false,
  job_grant: null,
  versions: [
    {
      version_number: 2,
      digest: 'sha256:2',
      created_by: OWNER_ID,
      created_at: '2026-10-20T09:00:00Z',
      contract_drift: [],
    },
    {
      version_number: 1,
      digest: 'sha256:1',
      created_by: OWNER_ID,
      created_at: '2026-10-10T09:00:00Z',
      contract_drift: [],
    },
  ],
  versions_next_before: null,
  version: {
    version_number: 2,
    digest: 'sha256:2',
    created_by: OWNER_ID,
    created_at: '2026-10-20T09:00:00Z',
    contract_drift: [],
    definition: DEFINITION_V2,
    yaml: YAML_V2,
  },
}

export const VERSION_1: WorkflowShow = {
  ...SHOW,
  version: {
    version_number: 1,
    digest: 'sha256:1',
    created_by: OWNER_ID,
    created_at: '2026-10-10T09:00:00Z',
    contract_drift: [],
    definition: {},
    yaml: YAML_V1,
  },
}

export const LIST: WorkflowListItem[] = [
  {
    artifact_id: WF_ID,
    title: 'Support watch',
    owner_user_id: OWNER_ID,
    owner_name: 'Olga Owner',
    owner_email: 'owner@example.com',
    latest_version: 2,
    active_version: 1,
    paused_reason: null,
    updated_at: '2026-10-20T09:00:00Z',
    instance: false,
    step_count: 0,
    viewer_is_deputy: false,
    needs_reactivation: false,
    agent_stopped: false,
  },
  {
    artifact_id: 'wf-2',
    title: 'Weekly digest',
    owner_user_id: 'u-other',
    owner_name: 'Omar Other',
    owner_email: 'other@example.com',
    latest_version: 1,
    active_version: null,
    paused_reason: null,
    updated_at: '2026-10-15T09:00:00Z',
    instance: false,
    step_count: 0,
    viewer_is_deputy: false,
    needs_reactivation: false,
    agent_stopped: false,
  },
  {
    artifact_id: 'wf-3',
    title: 'Nightly sync',
    owner_user_id: OWNER_ID,
    owner_name: 'Olga Owner',
    owner_email: 'owner@example.com',
    latest_version: 3,
    active_version: 3,
    paused_reason: 'failure_threshold',
    updated_at: '2026-10-12T09:00:00Z',
    instance: false,
    step_count: 0,
    viewer_is_deputy: false,
    needs_reactivation: false,
    agent_stopped: false,
  },
]

export const READINESS_RED: WorkflowReadiness = {
  artifact_id: WF_ID,
  version_number: 2,
  digest: 'sha256:2',
  ready: false,
  readiness_state: 'ready_to_activate',
  authority_epoch: 1,
  current_activation_id: 'a-1',
  activation_impact: {
    activation_id: 'a-1',
    version_number: 1,
    capped: false,
    runs: [
      {
        id: 'run-open-1',
        mode: 'live',
        state: 'running',
        trigger_kind: 'manual',
        initiator_user_id: 'u1',
        initiator_name: 'Dana',
        created_at: '2026-12-05T09:00:00Z',
        unsettled: false,
        nested: false,
        calling_workflow: null,
        waits_for: [],
      },
      {
        id: 'run-open-2',
        mode: 'test',
        state: 'running',
        trigger_kind: 'manual',
        initiator_user_id: 'u1',
        initiator_name: 'Dana',
        created_at: '2026-12-05T09:05:00Z',
        unsettled: false,
        nested: false,
        calling_workflow: null,
        waits_for: [],
      },
    ],
  },
  changes: {
    against_version: 1,
    against_activation_id: 'a-1',
    steps: [{ name: 'notify', change: 'changed' }],
    other: [],
  },
  checks: [
    {
      code: 'owner_active',
      status: 'ok',
      kind: 'local',
      message: 'the owner account is active',
      path: '',
      subject: null,
      fix_url: '',
    },
    {
      code: 'disclosure_unacknowledged',
      status: 'red',
      kind: 'local',
      message: 'the owner has to acknowledge that Support Desk comments reach #support-alerts',
      path: '',
      subject: 'ack-1',
      fix_url: '',
    },
  ],
  disclosure: {
    acknowledgements_required: [
      { pair_id: 'pair-1', text: 'Support Desk comments reach #support-alerts' },
      { pair_id: 'pair-2', text: 'Support Desk tickets reach #support-alerts' },
    ],
    acknowledgements: [
      {
        acknowledgement_id: 'ack-1',
        pair_ids: ['pair-1', 'pair-2'],
        destination: { kind: 'slack_channel', value: '#support-alerts' },
        sources: [{ kind: 'linear_project', value: 'SUP', label: 'Support Desk' }],
        text: 'Support Desk comments reach #support-alerts',
      },
    ],
    blocked: [],
  },
  duration_ms: 12,
  probed_connections: 0,
  blocking_count: 0,
  to_confirm_count: 1,
  probe_scope: 'local',
}

export const READINESS_PROBED: WorkflowReadiness = {
  ...READINESS_RED,
  readiness_state: 'needs_attention',
  probed_connections: 1,
  blocking_count: 1,
  probe_scope: 'live',
  checks: [
    ...READINESS_RED.checks,
    {
      code: 'connection_unreachable',
      status: 'red',
      kind: 'probe',
      message: 'Slack did not answer',
      path: '',
      subject: 'Slack',
      fix_url: '',
    },
  ],
}

export const CONSENT: WorkflowConsent = {
  id: 'c-1',
  artifact_id: WF_ID,
  person_user_id: LENDER_ID,
  person_name: 'Lena Lender',
  person_email: 'lender@example.com',
  connection_ref: 'gmail',
  scope: { operations: ['gmail.send'] },
  succession_allowed: false,
  expires_at: '2026-12-31T00:00:00Z',
  granted_at: '2026-10-01T00:00:00Z',
  revoked_at: null,
  revoked_by: null,
  live: true,
  reactivation_required: false,
}

export const DEPUTIES: WorkflowDeputies = {
  deputies: [
    {
      artifact_id: WF_ID,
      deputy_user_id: 'u-dep',
      deputy_name: 'Dana Deputy',
      deputy_email: 'dana@example.com',
      granted_by: OWNER_ID,
      granted_at: '2026-10-01T00:00:00Z',
      ends_at: '2026-11-03T00:00:00Z',
    },
  ],
  events: [],
}

export const RUN_LIVE = {
  id: 'run-live',
  artifact_id: WF_ID,
  activation_id: 'a-1',
  mode: 'live',
  state: 'running',
  trigger_kind: 'schedule',
  owner_user_id: OWNER_ID,
  initiator_user_id: null,
  seeded_from_run_id: null,
  error: null,
  cancel_requested_at: null,
  created_at: '2026-10-27T08:00:00Z',
  started_at: '2026-10-27T08:00:01Z',
  finished_at: null,
}

export const RUN_TEST = {
  ...RUN_LIVE,
  id: 'run-test',
  mode: 'test',
  state: 'succeeded',
  trigger_kind: 'manual',
  initiator_user_id: OWNER_ID,
  finished_at: '2026-10-27T08:05:00Z',
}

export const RUNS_SUMMARY = {
  runs: 2,
  steps_executed: 7,
  total_usd: '1.5',
  average_usd: '0.75',
  cost_final: true,
  has_runs: true,
  since: '2026-09-28T00:00:00Z',
  until: '2026-10-29T00:00:00Z',
}

const STEP_BASE = {
  run_id: 'run-test',
  branch: '',
  iteration: 0,
  attempts: 1,
  max_attempts: 3,
  output: null,
  started_at: '2026-10-27T08:00:02Z',
  finished_at: '2026-10-27T08:00:03Z',
}

export const RUN_TEST_DETAIL = {
  run: RUN_TEST,
  runs: [],
  steps: [
    {
      ...STEP_BASE,
      id: 'sr-read',
      step_path: 'read',
      state: 'succeeded',
      decision: null,
      output: { problem: true, count: 2 },
    },
    {
      ...STEP_BASE,
      id: 'sr-notify',
      step_path: 'notify',
      state: 'succeeded',
      decision: {
        simulated: true,
        receipt: { label: 'simulated', contract: 'slack.post_message' },
      },
      output: { ref: 'simulated-notify', simulated: true },
    },
  ],
  invocations: [],
  paths: {
    mode: 'test',
    exercised: ['read', 'notify'],
    not_exercised: ['escalate'],
    simulated_writes: ['notify'],
    seeded: [],
    deduped: [],
  },
}

export const RUN_LIVE_DETAIL = {
  run: RUN_LIVE,
  runs: [],
  steps: [
    {
      ...STEP_BASE,
      run_id: 'run-live',
      id: 'sr-live-notify',
      step_path: 'notify',
      state: 'succeeded',
      decision: null,
      output: { ref: 'slack-123' },
    },
  ],
  invocations: [
    {
      id: 'inv-1',
      run_id: 'run-live',
      step_run_id: 'sr-live-notify',
      contract_name: 'slack.post_message',
      effect: 'write',
      state: 'succeeded',
      attempts: [{ id: 'att-1', attempt_no: 1, state: 'accepted', error: null }],
      receipts: [{ id: 'rec-1', state: 'accepted', provider_ref: 'slack-123' }],
    },
  ],
  paths: {
    mode: 'live',
    exercised: ['notify'],
    not_exercised: [],
    simulated_writes: [],
    seeded: [],
    deduped: [],
  },
}

export const APPROVAL = {
  id: 'ap-1',
  artifact_id: WF_ID,
  run_id: 'run-live',
  step: 'notify',
  contract: 'slack.post_message',
  stage: 1,
  policy: 'person',
  owner_routed: false,
  payload_hash: 'sha256:payload1',
  evidence_digest: 'sha256:e',
  policy_digest: 'sha256:p',
  expires_at: '2026-10-28T08:00:00Z',
  created_at: '2026-10-27T08:00:00Z',
  content: {
    destination: { channel: '#support-alerts' },
    payload: { text: 'Two customers cannot log in' },
    evidence: {},
  },
  origins: [
    {
      field: 'channel',
      declared: true,
      truncated: false,
      sources: [{ kind: 'binding', binding: 'channel', binding_kind: 'slack_channel' }],
    },
    {
      field: 'text',
      declared: true,
      truncated: false,
      sources: [{ kind: 'step', step: 'assess', path: ['output'], producer: 'agent' }],
    },
  ],
}

export const APPROVAL_DETAIL = {
  ...APPROVAL,
  state: 'pending',
  workflow_title: 'Support alerts',
  workflow_url: `/workflows/${WF_ID}?tab=runs&run=run-live`,
}

export const APPROVAL_UNVERIFIED = { ...APPROVAL, id: 'ap-3', content: null }
