import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { sessionFetch } from '../../api/sessionExpiry'
import { readBootstrap } from '../../bootstrap'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import type { AgentsIndex } from '../agents-list/model'
import { computerOfAgent, type Computer, type ComputerFile, type ComputerService } from './model'

async function call<T>(
  method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  path: string,
  body?: unknown,
): Promise<T> {
  const res = await sessionFetch(path, {
    method,
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const failure = (await res.json().catch(() => null)) as {
      detail?: unknown
    } | null
    throw new ApiError(`${res.status}`, res.status, [], failure?.detail)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const COMPUTERS_KEY = ['computers'] as const
export const computerKey = (id: string) => ['computers', id] as const
export const filesKey = (id: string, path: string) => ['computers', id, 'files', path] as const
export const servicesKey = (id: string) => ['computers', id, 'services'] as const
export const snapshotsKey = (id: string) => ['computers', id, 'snapshots'] as const
export const loginsKey = (id: string) => ['computers', id, 'logins'] as const
export const screenProbeKey = (id: string) => ['computers', id, 'screen-probe'] as const

const base = (id: string) => `/api/v1/computers/${encodeURIComponent(id)}`

export const computersApi = {
  list: (): Promise<Computer[]> => call('GET', '/api/v1/computers'),
  get: (id: string): Promise<Computer> => call('GET', base(id)),
  create: (body: { name: string; kind?: 'auto' | 'vm' | 'container' }): Promise<Computer> =>
    call('POST', '/api/v1/computers', body),
  start: (id: string): Promise<Computer> => call('POST', `${base(id)}/start`),
  hibernate: (id: string): Promise<Computer> => call('POST', `${base(id)}/hibernate`),
  reset: (id: string): Promise<Computer> => call('POST', `${base(id)}/reset`),
  setSites: (id: string, sites: string[]): Promise<Computer> =>
    call('PUT', `${base(id)}/sites`, { sites }),
  logins: (id: string): Promise<ComputerLogin[]> => call('GET', `${base(id)}/logins`),
  addLogin: (
    id: string,
    body: { origin: string; username: string; password: string; label?: string },
  ): Promise<ComputerLogin> => call('POST', `${base(id)}/logins`, body),
  removeLogin: (id: string, loginId: string): Promise<void> =>
    call('DELETE', `${base(id)}/logins/${encodeURIComponent(loginId)}`),
  remove: (id: string): Promise<void> => call('DELETE', base(id)),
  setAgents: (id: string, agentIds: string[]): Promise<Computer> =>
    call('PUT', `${base(id)}/agents`, { agent_ids: agentIds }),
  files: (id: string, path: string): Promise<ComputerFile[]> =>
    call('GET', `${base(id)}/files?path=${encodeURIComponent(path)}`),
  services: (id: string): Promise<ComputerService[]> => call('GET', `${base(id)}/services`),
  stopService: (id: string, container: string): Promise<void> =>
    call('POST', `${base(id)}/services/${encodeURIComponent(container)}/stop`),
  takeControl: (id: string, display?: string | null): Promise<Computer> =>
    call('POST', `${base(id)}/take-control`, display ? { display } : undefined),
  handBack: (id: string): Promise<Computer> => call('POST', `${base(id)}/hand-back`, { note: '' }),
  reopenHand: (id: string, requestedAt: string | null): Promise<Computer> =>
    call('POST', `${base(id)}/hand-back`, { note: '', reopen: true, requested_at: requestedAt }),
  snapshots: (id: string): Promise<ComputerSnapshot[]> => call('GET', `${base(id)}/snapshots`),
  takeSnapshot: (id: string): Promise<ComputerSnapshot> => call('POST', `${base(id)}/snapshots`),
  restoreSnapshot: (id: string, name: string): Promise<Computer> =>
    call('POST', `${base(id)}/snapshots/${encodeURIComponent(name)}/restore`),
  agentComputer: (slug: string): Promise<{ source: string; computer: Computer | null }> =>
    call('GET', `/api/v1/agents/${encodeURIComponent(slug)}/computer`),
  teachStart: (id: string): Promise<unknown> => call('POST', `${base(id)}/teach/start`),
  teachStop: (id: string, name: string, recordingId?: string | null): Promise<TeachDraft> =>
    call('POST', `${base(id)}/teach/stop`, { name, recording_id: recordingId ?? '' }),
}

export type ComputerLogin = components['schemas']['LoginOut']

export type ComputerSnapshot = { name: string; created_at: string }

export type TeachDraft = { skill_id: string; skill_name: string }

export function useTeach() {
  const client = useQueryClient()
  const settle = () => {
    void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
  }
  const start = useMutation({
    mutationFn: (computer: Pick<Computer, 'id'>) => computersApi.teachStart(computer.id),
    meta: { success: 'Teaching started. Do the task on the screen, then stop and save it' },
    onSuccess: settle,
  })
  const stop = useMutation({
    mutationFn: (args: { id: string; name: string; recordingId?: string | null }) =>
      computersApi.teachStop(args.id, args.name, args.recordingId),
    meta: { success: 'Saved as a private draft skill in your Library', errorShownInline: true },
    onSuccess: settle,
  })
  return { start, stop }
}

export function useHand() {
  const client = useQueryClient()
  const settle = (computer: Computer) => {
    void client.invalidateQueries({ queryKey: computerKey(computer.id) })
    void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
  }
  const take = useMutation({
    mutationFn: (target: Pick<Computer, 'id'> & { display?: string | null }) =>
      computersApi.takeControl(target.id, target.display),
    meta: {
      success: 'You have the screen',
    },
    onSuccess: settle,
  })
  const give = useMutation({
    mutationFn: (computer: Pick<Computer, 'id'>) => computersApi.handBack(computer.id),
    meta: { success: 'Screen handed back.' },
    onSuccess: settle,
  })
  const reopen = useMutation({
    mutationFn: (target: { id: string; requestedAt: string | null }) =>
      computersApi.reopenHand(target.id, target.requestedAt),
    meta: { success: 'Asked the agent to open the page again and ask once more' },
    onSuccess: settle,
  })
  return { take, give, reopen }
}

export function computersAvailable(): boolean {
  try {
    return readBootstrap().nav?.can.can_computers === true
  } catch {
    return false
  }
}

export const OWN_AGENTS_KEY = ['computers', 'own-agents'] as const

export function ownAgents(): Promise<{ id: string; name: string }[]> {
  return call<AgentsIndex>('GET', '/api/v1/agents/index').then((index) =>
    index.agents.filter((agent) => agent.mine).map(({ id, name }) => ({ id, name })),
  )
}

const WAKE_POLL_MS = 3000
const SCREENS_POLL_MS = 15000
const STATUS_POLL_MS = 15000

export function useComputer(id: string | undefined) {
  const client = useQueryClient()
  return useQuery({
    queryKey: computerKey(id ?? ''),
    queryFn: async ({ signal }) => {
      const computer = await computersApi.get(id!)
      if (signal.aborted) return computer
      client.setQueryData<Computer[]>(COMPUTERS_KEY, (rows) =>
        rows?.map((row) =>
          row.id === computer.id && row.status !== computer.status
            ? { ...row, status: computer.status }
            : row,
        ),
      )
      return computer
    },
    enabled: Boolean(id),
    retry: false,
    refetchInterval: (query) => {
      const data = query.state.data
      if (
        data &&
        (data.status === 'starting' ||
          (data.status === 'running' && data.ready !== null && !data.ready))
      )
        return WAKE_POLL_MS
      return data?.status === 'running' && data.screens != null ? SCREENS_POLL_MS : STATUS_POLL_MS
    },
  })
}

export function useHibernateComputer() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (computer: Pick<Computer, 'id'>) => computersApi.hibernate(computer.id),
    meta: { success: 'The computer is asleep' },
    onSuccess: (computer) => {
      client.setQueryData(computerKey(computer.id), computer)
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
    },
    onError: (error, computer) => {
      toast.error(`Couldn’t hibernate the computer: ${humanError(error)}`)
      void client.invalidateQueries({ queryKey: computerKey(computer.id) })
    },
  })
}

export function useStartComputer() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (computer: Pick<Computer, 'id' | 'name'>) => computersApi.start(computer.id),
    meta: { success: 'Starting your computer' },
    onMutate: async (computer) => {
      await client.cancelQueries({ queryKey: computerKey(computer.id) })
      client.setQueryData<Computer>(computerKey(computer.id), (row) =>
        row ? { ...row, status: 'starting' } : row,
      )
    },
    onSuccess: (computer) => {
      client.setQueryData(computerKey(computer.id), computer)
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
    },
    onError: (error, computer) => {
      toast.error(`Couldn’t start the computer: ${humanError(error)}`)
      void client.invalidateQueries({ queryKey: computerKey(computer.id) })
    },
  })
}

const useComputerList = () =>
  useQuery({
    queryKey: COMPUTERS_KEY,
    queryFn: computersApi.list,
    enabled: computersAvailable(),
    retry: false,
  })

export function useAgentComputer(agentId: string) {
  return computerOfAgent(useComputerList().data, agentId)
}

export function useComputersSettled() {
  const list = useComputerList()
  return !computersAvailable() || list.isFetched
}
