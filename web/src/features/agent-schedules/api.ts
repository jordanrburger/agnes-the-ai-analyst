import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  AgentRun,
  AgentRunDetail,
  AgentRunList,
  AttentionAcknowledge,
  OwnerSchedules,
  RunNow,
  Schedule,
  UpdateScheduleRequest,
} from './types'

export function agentSchedulesApi(api: ApiClient) {
  return {
    list: (): Promise<OwnerSchedules> => unwrap(api.GET('/api/v1/agent-schedules')),
    update: (slug: string, scheduleId: string, body: UpdateScheduleRequest): Promise<Schedule> =>
      unwrap(
        api.PATCH('/api/v1/agents/{slug}/schedules/{schedule_id}', {
          params: { path: { slug, schedule_id: scheduleId } },
          body,
        }),
      ),
    remove: (slug: string, scheduleId: string) =>
      unwrap(
        api.DELETE('/api/v1/agents/{slug}/schedules/{schedule_id}', {
          params: { path: { slug, schedule_id: scheduleId } },
        }),
      ),
    runNow: (slug: string, scheduleId: string): Promise<RunNow> =>
      unwrap(
        api.POST('/api/v1/agents/{slug}/schedules/{schedule_id}/runs', {
          params: { path: { slug, schedule_id: scheduleId } },
        }),
      ),
    listRuns: (slug: string, scheduleId: string): Promise<AgentRunList> =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs', {
          params: {
            path: { slug },
            query: { trigger_kind: 'schedule', trigger_ref: scheduleId },
          },
        }),
      ),
    getRun: (slug: string, runId: string): Promise<AgentRunDetail> =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs/{run_id}', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    acknowledgeRun: (slug: string, runId: string): Promise<AgentRun> =>
      unwrap(
        api.POST('/api/v1/agents/{slug}/runs/{run_id}/acknowledge', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    unacknowledgeRun: (slug: string, runId: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/v1/agents/{slug}/runs/{run_id}/acknowledge', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    acknowledgeAttention: (
      scheduleId?: string,
      options: { keepalive?: boolean } = {},
    ): Promise<AttentionAcknowledge> =>
      unwrap(
        api.POST('/api/v1/agent-runs/attention/acknowledge', {
          body: scheduleId ? { schedule_id: scheduleId } : {},
          ...(options.keepalive ? { keepalive: true } : {}),
        }),
      ),
  }
}

export type AgentSchedulesApi = ReturnType<typeof agentSchedulesApi>
