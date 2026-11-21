import { useReducer, useRef } from 'react'
import type { McpSourcesApi } from './api'
import * as effects from './connectEffects'
import { connectReducer, hasSource, initialConnectState, isAbandonable } from './connectReducer'
import type { CatalogEntry, Group, OAuthClientConfigRequest } from './types'

export type { ConnectPhase, ErrorLink } from './connectReducer'
export type { Notify } from './connectEffects'

export interface ConnectFlowDeps {
  client: McpSourcesApi
  brand: string
  notify: effects.Notify
  onChanged: () => Promise<unknown> | void
  onClose: () => void
}

export function useConnectFlow({ client, brand, notify, onChanged, onClose }: ConnectFlowDeps) {
  const [state, dispatch] = useReducer(connectReducer, initialConnectState)
  const epoch = useRef(0)

  const fx: effects.ConnectEffects = {
    client,
    brand,
    notify,
    onChanged,
    onClose,
    dispatch,
    reset: () => {
      epoch.current += 1
      dispatch({ type: 'reset' })
    },
    beginRun: () => effects.staleGuard(epoch),
  }

  return {
    phase: state.phase,
    error: state.error,
    errorLink: state.errorLink,
    busy: state.busy,
    progress: state.progress,
    leaving: state.leaving,
    abandonable: isAbandonable(state),
    hasSource: hasSource(state),
    selectedGroups: state.selectedGroups,
    setSelectedGroups: (ids: ReadonlySet<string>) => dispatch({ type: 'select-groups', ids }),
    defaultGroups: (ids: ReadonlySet<string>) => dispatch({ type: 'default-groups', ids }),
    allowWrites: state.allowWrites,
    setAllowWrites: (on: boolean) => dispatch({ type: 'allow-writes', on }),
    choose: (entry: CatalogEntry) => dispatch({ type: 'choose', entry }),
    backToCatalog: () => dispatch({ type: 'back' }),
    submit: (token: string, params: Record<string, string>) =>
      effects.submit(fx, state, token, params),
    enable: (groups: Group[]) => effects.enable(fx, state, groups),
    saveManualClient: (body: OAuthClientConfigRequest) => effects.saveManualClient(fx, state, body),
    connectOwnAccount: () => effects.connectOwnAccount(state),
    dismiss: () => effects.dismiss(fx, state),
    discard: () => effects.discard(fx, state),
    keepEditing: () => dispatch({ type: 'leaving', leaving: false }),
    settle: () => effects.settle(fx, state),
  }
}
