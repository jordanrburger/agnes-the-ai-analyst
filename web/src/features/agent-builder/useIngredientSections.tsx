import { useRouteContext } from '@tanstack/react-router'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { CapabilitiesSection } from '../agent-settings/CapabilitiesSection'
import {
  CapabilitiesPicker,
  KnowledgePicker,
  type PickerKind,
} from '../agent-settings/IngredientPicker'
import { KnowledgeSection } from '../agent-settings/KnowledgeSection'
import {
  NEW_AGENT_ID,
  type BuilderAgent,
  type IndexRow,
  type PageContext,
  type WorkingCopy,
} from '../agent-settings/model'
import { SurfacesSection } from './SurfacesSection'
import { useIngredients } from '../agent-settings/useIngredients'

export interface IngredientSectionsInput {
  agent: BuilderAgent | null
  row: IndexRow | null
  context: PageContext | null
  isNew: boolean
  readOnly: boolean
  firstNumber: number
  onEdit: <K extends keyof WorkingCopy>(field: K, value: WorkingCopy[K]) => void
}

export interface IngredientSections {
  sections: ReactNode
  moreSections: ReactNode
}

export function useIngredientSections(
  api: ApiClient,
  { agent, row, context, isNew, readOnly, firstNumber, onEdit }: IngredientSectionsInput,
): IngredientSections {
  const { bootstrap } = useRouteContext({ from: '__root__' })
  const can = bootstrap.nav?.can ?? {}
  const pluginsNav = can.plugins_destination === true && can.named_browse_destinations !== true
  const [picker, setPicker] = useState<PickerKind | null>(null)
  const kind = row?.ownership.kind
  const owned = isNew || kind === 'mine' || kind === undefined
  const mine = isNew || kind !== 'shared'
  const saved = !!agent && agent.id !== NEW_AGENT_ID && !isNew
  const ingredients = useIngredients(api, {
    agentId: agent?.id ?? NEW_AGENT_ID,
    saved,
    canHoldTokens: mine,
    hasConnections: (agent?.connections.length ?? 0) > 0,
  })

  if (!agent || !context) return { sections: null, moreSections: null }

  const dataGaps = isNew ? (context.template_prefill?.fields?.data_gaps ?? []) : []
  const close = () => setPicker(null)

  return {
    sections: (
      <>
        <KnowledgeSection
          number={firstNumber}
          agent={agent}
          readOnly={readOnly}
          owned={owned}
          pool={context.knowledge}
          attachedNames={context.attached_names}
          artifactReach={context.switches.artifact_reach}
          dataGaps={dataGaps}
          onChange={(knowledge) => onEdit('knowledge', knowledge)}
          onAdd={() => setPicker('knowledge')}
        />
        <CapabilitiesSection
          number={firstNumber + 1}
          agent={agent}
          readOnly={readOnly}
          mine={mine}
          saved={saved}
          pluginsNav={pluginsNav}
          ingredients={ingredients}
          onEdit={onEdit}
          onAdd={() => setPicker('capabilities')}
        />
        {picker === 'knowledge' && (
          <KnowledgePicker
            pool={context.knowledge}
            attached={agent.knowledge}
            onChange={(knowledge) => onEdit('knowledge', knowledge)}
            onClose={close}
          />
        )}
        {picker === 'capabilities' && (
          <CapabilitiesPicker
            plugins={ingredients.plugins ?? []}
            connections={ingredients.connections ?? []}
            connectionsFailed={ingredients.connectionsFailed}
            isAdmin={context.viewer.is_admin}
            attachedPlugins={agent.plugins}
            attachedConnections={agent.connections}
            onPlugins={(plugins) => onEdit('plugins', plugins)}
            onConnections={(connections) => onEdit('connections', connections)}
            onClose={close}
          />
        )}
      </>
    ),
    moreSections: (
      <SurfacesSection
        number={firstNumber + 3}
        surfaces={agent.surfaces}
        readOnly={readOnly}
        onChange={(surfaces) => onEdit('surfaces', surfaces)}
      />
    ),
  }
}
