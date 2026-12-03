import { Badge, Button, Checkbox, FormGroup, Label, TextInput, Textarea } from '@keboola/design'
import { ListSearch, LongList, Note, StateView, matchesAllTerms } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import { mcpDisplayNamesOn } from '../mcp-sources/displayName'
import type { Group } from '../mcp-sources/types'
import {
  AUTH_METHODS,
  TRANSPORTS,
  canCheck,
  signsInPerUser,
  type BuilderTool,
  type McpDraft,
} from './draft'
import { Segmented } from '../../patterns/Segmented'
import { pluralize } from '../../patterns/pluralize'
import { useUrlSearchTerm } from '../../patterns/listState'
import { useBrand } from '../../brand'

const GROUPS = { one: 'group', other: 'groups' }
const TOOLS = { one: 'tool', other: 'tools' }

export interface SourceFormProps {
  draft: McpDraft
  onChange: (draft: McpDraft) => void
  secret: string
  onSecretChange: (secret: string) => void
  tools: BuilderTool[]
  onToolsChange: (tools: BuilderTool[]) => void
  checking: boolean
  checkError: string | null
  onCheck: () => void
  groups: Group[] | undefined
  groupsFailed: boolean
  groupIds: string[]
  onGroupIdsChange: (ids: string[]) => void
  partialGroupIds?: string[]
  accessUnsaved?: boolean
  pending: boolean
}

function Field({
  id,
  label,
  hint,
  children,
}: {
  id: string
  label: string
  hint?: string
  children: React.ReactNode
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>
        {label}
        {hint && <span className="tw:text-muted-foreground"> — {hint}</span>}
      </Label>
      {children}
    </FormGroup>
  )
}

function Choice({
  label,
  options,
  value,
  pending,
  onChange,
}: {
  label: string
  options: { value: string; label: string }[]
  value: string
  pending: boolean
  onChange: (value: string) => void
}) {
  return (
    <Segmented
      type="single"
      size="small"
      aria-label={label}
      value={value}
      disabled={pending}
      onValueChange={(next: string) => {
        if (next) onChange(next)
      }}
    >
      {options.map((option) => (
        <Segmented.Item key={option.value} value={option.value}>
          {option.label}
        </Segmented.Item>
      ))}
    </Segmented>
  )
}

function ConnectionSection({
  draft,
  onChange,
  pending,
}: Pick<SourceFormProps, 'draft' | 'onChange' | 'pending'>) {
  const brand = useBrand()
  const stdio = draft.transport === 'stdio'
  const displayNames = mcpDisplayNamesOn()
  return (
    <BuilderSection
      number={1}
      title="Connection"
      summary={draft.name || (stdio ? draft.command : draft.url) || 'not set yet'}
      defaultOpen
    >
      <Field
        id="mcp-name"
        label={displayNames ? 'Display name' : 'Name'}
        hint={
          displayNames
            ? `what people see in ${brand.full}; the technical name is made from it when the source is added`
            : 'what it is called in the source list'
        }
      >
        <TextInput
          id="mcp-name"
          value={draft.name}
          placeholder={displayNames ? 'Acme CRM' : 'acme_crm'}
          disabled={pending}
          onValueChange={(name) => onChange({ ...draft, name })}
        />
      </Field>
      <Field id="mcp-transport" label="Transport">
        <Choice
          label="Transport"
          options={TRANSPORTS}
          value={draft.transport}
          pending={pending}
          onChange={(transport) => onChange({ ...draft, transport, introspected: false })}
        />
      </Field>
      {stdio ? (
        <>
          <Field id="mcp-command" label="Command" hint="the executable the subprocess runs">
            <TextInput
              id="mcp-command"
              value={draft.command}
              placeholder="npx"
              disabled={pending}
              onValueChange={(command) => onChange({ ...draft, command, introspected: false })}
            />
          </Field>
          <Field id="mcp-args" label="Arguments" hint="one per line">
            <Textarea
              id="mcp-args"
              value={(draft.args ?? []).join('\n')}
              placeholder={'-y\n@acme/crm-mcp'}
              disabled={pending}
              onChange={(event) =>
                onChange({ ...draft, args: event.target.value.split('\n'), introspected: false })
              }
            />
          </Field>
        </>
      ) : (
        <Field id="mcp-url" label="Endpoint URL">
          <TextInput
            id="mcp-url"
            value={draft.url}
            placeholder="https://mcp.example.com/sse"
            disabled={pending}
            onValueChange={(url) => onChange({ ...draft, url, introspected: false })}
          />
        </Field>
      )}
    </BuilderSection>
  )
}

function AuthSection({
  draft,
  onChange,
  secret,
  onSecretChange,
  pending,
}: Pick<SourceFormProps, 'draft' | 'onChange' | 'secret' | 'onSecretChange' | 'pending'>) {
  const method = draft.auth_decided ? draft.auth_method || 'none' : ''
  const label = AUTH_METHODS.find((option) => option.value === method)?.label
  const stdio = draft.transport === 'stdio'
  return (
    <BuilderSection
      number={2}
      title="Authentication"
      summary={label ?? 'not decided yet'}
      defaultOpen
    >
      <Choice
        label="Authentication"
        options={AUTH_METHODS}
        value={method}
        pending={pending}
        onChange={(auth_method) =>
          onChange({ ...draft, auth_method, auth_decided: true, introspected: false })
        }
      />
      {method === 'bearer' && (
        <>
          <Field
            id="mcp-secret-env"
            label="Token variable"
            hint={
              stdio
                ? 'the NAME of the variable the command reads the token from, never the token'
                : 'optional: the NAME of an allowlisted server variable, never the token. Leave it empty and store the token below.'
            }
          >
            <TextInput
              id="mcp-secret-env"
              value={draft.auth_secret_env}
              placeholder={stdio ? 'ACME_MCP_TOKEN' : undefined}
              disabled={pending}
              onValueChange={(auth_secret_env) =>
                onChange({ ...draft, auth_secret_env, introspected: false })
              }
            />
          </Field>
          <Field id="mcp-secret" label="Token" hint="stored in the vault, never shown again">
            <TextInput
              id="mcp-secret"
              type="password"
              autoComplete="off"
              value={secret}
              placeholder="paste the token"
              disabled={pending}
              onValueChange={(value) => {
                onSecretChange(value)
                onChange({ ...draft, introspected: false })
              }}
            />
          </Field>
          <Note tone="neutral">
            The token goes to the vault on Save and is never rendered back. The variable name is
            what the source stores and what you will see afterwards.
          </Note>
        </>
      )}
      {method === 'oauth' && (
        <Note tone="neutral">
          Each analyst connects their own account in the browser. Saving registers the OAuth client
          and takes you to the sign-in page. A server that does not register clients on its own is
          set up by hand on the source page.
        </Note>
      )}
      {method === 'none' && (
        <Note tone="neutral">
          Nothing is sent with the connection. Fine for a server that is already reachable only from
          inside your network.
        </Note>
      )}
    </BuilderSection>
  )
}

function toolBadge(tool: BuilderTool) {
  if (tool.readOnly === false) return <Badge color="amber-inverse">writes</Badge>
  if (tool.readOnly == null) return <Badge color="gray-inverse">unmarked</Badge>
  return null
}

function ToolsSection({
  draft,
  tools,
  onToolsChange,
  checking,
  checkError,
  onCheck,
  pending,
}: Pick<
  SourceFormProps,
  'draft' | 'tools' | 'onToolsChange' | 'checking' | 'checkError' | 'onCheck' | 'pending'
>) {
  const { term, setTerm } = useUrlSearchTerm('tools_q')
  const enabled = tools.filter((tool) => tool.enabled).length
  const summary = draft.introspected
    ? `${enabled} of ${tools.length} enabled`
    : 'connection not checked yet'
  const toggle = (name: string, on: boolean) =>
    onToolsChange(tools.map((tool) => (tool.name === name ? { ...tool, enabled: on } : tool)))
  return (
    <BuilderSection
      number={3}
      title="Tools"
      summary={summary}
      defaultOpen
      actions={
        <Button
          variant="secondary"
          size="small"
          disabled={pending || checking}
          disabledReason={
            canCheck(draft) ? undefined : 'Enter the server address or command first.'
          }
          onClick={onCheck}
        >
          {checking ? 'Checking…' : draft.introspected ? 'Check again' : 'Check connection'}
        </Button>
      }
    >
      {checking && <StateView state="loading" message="Reading the tool list from the server" />}
      {checkError && !checking && (
        <Note tone="warn" heading="The connection check failed">
          {checkError}
        </Note>
      )}
      {!checking && draft.introspected && tools.length === 0 && (
        <Note tone="neutral">The server answered but offers no tools.</Note>
      )}
      {!checking && !draft.introspected && !checkError && (
        <Note tone="neutral">
          {signsInPerUser(draft)
            ? 'Nothing to check with OAuth: the tools are found when the first person signs in.'
            : 'Check the connection to read the tools the server offers. Read-only tools arrive on; tools that write or are not marked arrive off.'}
        </Note>
      )}
      {draft.introspected && tools.length > 0 && (
        <>
          <ListSearch count={tools.length} noun={TOOLS} value={term} onChange={setTerm} />
          <LongList
            rows={tools}
            term={term}
            noun={TOOLS}
            matches={(tool, t) => matchesAllTerms(`${tool.name} ${tool.description ?? ''}`, t)}
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <Note tone="neutral">Nothing matches that.</Note>
              ) : (
                visible.map((tool) => (
                  <BuilderItem
                    key={tool.name}
                    title={tool.name}
                    actions={
                      <span className="tw:flex tw:items-center tw:gap-2">
                        {toolBadge(tool)}
                        <Checkbox
                          id={`mcp-tool-${tool.name}`}
                          aria-label={`Enable ${tool.name}`}
                          checked={tool.enabled}
                          disabled={pending}
                          onCheckedChange={(checked) => toggle(tool.name, checked === true)}
                        />
                      </span>
                    }
                  >
                    {tool.description}
                  </BuilderItem>
                ))
              )
            }
          </LongList>
        </>
      )}
    </BuilderSection>
  )
}

function AccessSection({
  draft,
  groups,
  groupsFailed,
  groupIds,
  onGroupIdsChange,
  partialGroupIds = [],
  accessUnsaved = false,
  pending,
}: Pick<
  SourceFormProps,
  | 'draft'
  | 'groups'
  | 'groupsFailed'
  | 'groupIds'
  | 'onGroupIdsChange'
  | 'partialGroupIds'
  | 'accessUnsaved'
  | 'pending'
>) {
  const { term, setTerm } = useUrlSearchTerm('groups_q')
  const toggle = (id: string) =>
    onGroupIdsChange(
      groupIds.includes(id) ? groupIds.filter((current) => current !== id) : [...groupIds, id],
    )
  const partial = partialGroupIds
    .filter((id) => !groupIds.includes(id))
    .map((id) => {
      const group = groups?.find((candidate) => candidate.id === id)
      return group ? group.display_name || group.name : id
    })
  const summary = groupIds.length
    ? accessUnsaved
      ? `${pluralize(groupIds.length, 'group')}, Member Access off`
      : pluralize(groupIds.length, 'group')
    : partial.length
      ? `${pluralize(partial.length, 'group')} with some tools`
      : signsInPerUser(draft)
        ? 'everyone'
        : 'admins only'
  return (
    <BuilderSection number={4} title="Access" summary={summary} defaultOpen>
      <Note tone={accessUnsaved ? 'warn' : 'neutral'}>
        {accessUnsaved
          ? "Member Access is off, so members of these groups can't connect to this source yet. Save turns it on for the groups chosen here."
          : signsInPerUser(draft)
            ? 'Members of these groups can connect their own account. With no group chosen, everyone can.'
            : 'These groups get the enabled tools once the source is registered.'}
      </Note>
      {partial.length > 0 && (
        <Note tone="neutral">
          {`Also granted some of its tools, one by one: ${partial.join(', ')}. Change those grants on the source's page.`}
        </Note>
      )}
      {groupsFailed ? (
        <Note tone="warn">Could not load the groups — try reloading.</Note>
      ) : !groups ? (
        <StateView state="loading" message="Loading groups" />
      ) : groups.length === 0 ? (
        <Note tone="neutral" action={{ label: 'Open Access', href: '/admin/access' }}>
          No groups yet — make one in Access.
        </Note>
      ) : (
        <>
          <ListSearch count={groups.length} noun={GROUPS} value={term} onChange={setTerm} />
          <LongList
            rows={groups}
            term={term}
            noun={GROUPS}
            matches={(group, t) =>
              matchesAllTerms(
                `${group.display_name || group.name} ${group.name} ${group.description ?? ''}`,
                t,
              )
            }
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <Note tone="neutral">Nothing matches that.</Note>
              ) : (
                visible.map((group) => {
                  const added = groupIds.includes(group.id)
                  return (
                    <BuilderItem
                      key={group.id}
                      title={group.display_name || group.name}
                      actions={
                        <Button
                          variant={added ? 'primary' : 'secondary'}
                          size="small"
                          disabled={pending}
                          onClick={() => toggle(group.id)}
                        >
                          {added ? 'Added' : 'Add'}
                        </Button>
                      }
                    >
                      {pluralize(group.member_count, 'member')}
                    </BuilderItem>
                  )
                })
              )
            }
          </LongList>
        </>
      )}
    </BuilderSection>
  )
}

export function SourceForm(props: SourceFormProps) {
  return (
    <>
      <ConnectionSection draft={props.draft} onChange={props.onChange} pending={props.pending} />
      <AuthSection {...props} />
      <ToolsSection {...props} />
      <AccessSection {...props} />
    </>
  )
}
