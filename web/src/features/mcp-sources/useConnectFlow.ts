import { useReducer, useRef } from 'react'
import type { McpSourcesApi } from './api'
import * as effects from './connectEffects'
import { connectReducer, hasSource, initialConnectState, isAbandonable } from './connectReducer'
import type { CatalogEntry, OAuthClientConfigRequest } from './types'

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
    selectedTools: state.selectedTools,
    setSelectedTools: (names: ReadonlySet<string>) => dispatch({ type: 'select-tools', names }),
    selectedGroups: state.selectedGroups,
    setSelectedGroups: (ids: ReadonlySet<string>) => dispatch({ type: 'select-groups', ids }),
    choose: (entry: CatalogEntry) => dispatch({ type: 'choose', entry }),
    backToCatalog: () => dispatch({ type: 'back' }),
    submit: (token: string) => effects.submit(fx, state, token),
    registerTools: () => effects.registerTools(fx, state),
    grant: () => effects.grant(fx, state),
    skipGrant: () => effects.skipGrant(fx, state),
    saveManualClient: (body: OAuthClientConfigRequest) => effects.saveManualClient(fx, state, body),
    connectOwnAccount: () => effects.connectOwnAccount(state),
    doneForNow: () => effects.doneForNow(fx, state),
    dismiss: () => effects.dismiss(fx, state),
    discard: () => effects.discard(fx, state),
    keepEditing: () => dispatch({ type: 'leaving', leaving: false }),
    settle: () => effects.settle(fx, state),
  }
}
