import { CodeBlock } from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { edgeTypes, nodeTypes } from './api'
import type { StepDeps } from './deps'
import { publishable } from './model'
import { errorDetail } from './status'

export const YAML_FILE_ACCEPT = {
  'application/yaml': ['.yaml', '.yml'],
  'text/yaml': ['.yaml', '.yml'],
}

export function advancedSection(deps: StepDeps): FormPageSection {
  const { client, draft } = deps
  const preview = JSON.stringify(
    {
      name: draft.name,
      node_types: publishable(nodeTypes(draft)),
      edge_types: publishable(edgeTypes(draft)),
    },
    null,
    2,
  )
  return {
    id: 'advanced',
    title: 'Advanced',
    description: 'Import a finished ontology file, or see the draft as it will be published.',
    collapsible: 'closed',
    fields: [
      { kind: 'code', name: 'yaml', label: 'Paste a finished ontology (YAML)' },
      { kind: 'file', name: 'file', label: 'Ontology file', accept: YAML_FILE_ACCEPT },
      {
        kind: 'readonly',
        name: 'leftovers',
        label: 'Import leftovers',
        value: draft.leftover_report ? (
          <CodeBlock code={draft.leftover_report} label="Import leftovers" />
        ) : (
          'No import run yet.'
        ),
      },
      {
        kind: 'readonly',
        name: 'preview',
        label: 'JSON preview',
        value: <CodeBlock code={preview} label="Ontology preview" />,
      },
    ],
    values: { yaml: '', file: null },
    submitLabel: 'Import into draft',
    onSubmit: async (values) => {
      const pasted = String(values.yaml ?? '').trim()
      const file = values.file instanceof File ? values.file : null
      if (!pasted && !file) {
        throw new Error('Paste an ontology YAML or upload a file before importing.')
      }
      try {
        const text = pasted || (await (file as File).text())
        const result = await client.importText(draft.id, text)
        await deps.adopt(result.draft)
        toast('Imported into the draft. Review it, then publish.', 'success')
      } catch (error) {
        throw new Error(errorDetail(error, 'Import failed'), { cause: error })
      }
    },
  }
}
