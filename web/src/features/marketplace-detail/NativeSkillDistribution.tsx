import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { AppLink, CopyValue, FactList, LoadFailed, StateView } from '../../patterns'
import { settingAnchor } from '../../patterns/settingsParts'
import { copyText } from '../../patterns/useCopy'

import { NATIVE_SKILLS_QUERY, type NativeSkillIdentity } from './nativeSkills'
const MCP_SETTINGS = '/admin/server-config/integrations'
const NATIVE_APPROVALS = `${MCP_SETTINGS}#${settingAnchor('mcp.native_skill_approvals')}`

type SkillStatus = components['schemas']['NativeSkillStatus']

const STATUS_TEXT: Record<SkillStatus['state'], string> = {
  available: 'Available to your compatible clients',
  not_added:
    'Unavailable to your clients. Add the skill or its plugin to your agents. If it is already added, ask an admin to check the package.',
  disabled: 'Skills over MCP is turned off on this instance.',
  unpublished: 'This version needs administrator approval for external clients.',
  unsupported: 'This package cannot be served over MCP.',
}

export function NativeSkillDistribution({
  api,
  identity,
  packageRevision,
}: {
  api: ApiClient
  identity: NativeSkillIdentity
  packageRevision?: number | string | null
}) {
  const [unavailableClipboardKey, setUnavailableClipboardKey] = useState<string>()
  const status = useQuery({
    queryKey: [...NATIVE_SKILLS_QUERY, identity, packageRevision],
    queryFn: () =>
      unwrap(
        api.GET('/api/v2/marketplace/native-skill', {
          params: { query: identity },
        }),
      ),
  })
  if (status.isPending)
    return <StateView state="loading" size="inline" message="Loading availability…" />
  if (status.isError) return <LoadFailed what="MCP availability" query={status} size="inline" />
  const { state, version, approval_key: approvalKey } = status.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList
        layout="properties"
        facts={[
          { label: 'Over MCP', value: STATUS_TEXT[state] },
          ...(version ? [{ label: 'MCP revision', value: version }] : []),
        ]}
      />
      {state === 'available' && (
        <p className="tw:m-0">
          <AppLink href="/connect">Connect a tool</AppLink>
        </p>
      )}
      {approvalKey && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button
            variant="secondary"
            size="small"
            onClick={async () => {
              const copied = await copyText(approvalKey, {
                copied: 'Skill version approval key copied',
                failed: 'Clipboard unavailable. Select the key below and copy it by hand.',
              })
              setUnavailableClipboardKey(copied ? undefined : approvalKey)
            }}
          >
            Copy approval key
          </Button>
          <AppLink href={NATIVE_APPROVALS}>Manage approved versions</AppLink>
        </div>
      )}
      {approvalKey && unavailableClipboardKey === approvalKey && (
        <CopyValue label="Approval key" value={approvalKey} />
      )}
    </div>
  )
}
