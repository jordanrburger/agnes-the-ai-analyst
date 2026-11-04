import { CopyField, Tabs, TabsContent, TooltipProvider } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { Fragment } from 'react'
import { LogoOrMonogram } from '../../patterns'
import type { McpConnectConfig, McpConnectEditor } from './types'

export interface EditorSetupProps {
  config: McpConnectConfig
  token?: string
}

function SnippetText({
  snippet,
  placeholder,
  token,
}: {
  snippet: string
  placeholder: string
  token?: string
}) {
  if (!token) return <>{snippet}</>
  const parts = snippet.split(placeholder)
  return (
    <>
      {parts.map((part, index) => (
        <Fragment key={index}>
          {index > 0 && <CopyField.Hidden>{token}</CopyField.Hidden>}
          {part}
        </Fragment>
      ))}
    </>
  )
}

function EditorPanel({
  editor,
  placeholder,
  token,
}: {
  editor: McpConnectEditor
  placeholder: string
  token?: string
}) {
  const value = token ? editor.snippet.replaceAll(placeholder, token) : editor.snippet
  const lines = editor.snippet.split('\n').length
  return (
    <CopyField.Root
      key={token ?? placeholder}
      value={value}
      mono
      minLines={lines}
      maxLines={lines * 2}
      hiddenByDefault={token !== undefined}
    >
      <CopyField.Label>{`${editor.label} config`}</CopyField.Label>
      <CopyField.Box>
        <CopyField.Children>
          <SnippetText snippet={editor.snippet} placeholder={placeholder} token={token} />
        </CopyField.Children>
        <CopyField.Reveal />
        <CopyField.Button />
      </CopyField.Box>
      <CopyField.Footer className="tw:mt-3">
        <Markdown>{editor.hint}</Markdown>
      </CopyField.Footer>
    </CopyField.Root>
  )
}

export function EditorSetup({ config, token }: EditorSetupProps) {
  const [first] = config.editors
  if (!first) return null
  const triggers = config.editors.map((editor) => ({
    value: editor.id,
    title: (
      <span className="tw:inline-flex tw:items-center tw:gap-2">
        <LogoOrMonogram name={editor.label} src={editor.icon_url} seed={editor.id} size={18} />
        {editor.label}
      </span>
    ),
  }))
  return (
    <TooltipProvider>
      <Tabs triggers={triggers} defaultValue={first.id} aria-label="Editor">
        {config.editors.map((editor) => (
          <TabsContent key={editor.id} value={editor.id}>
            <EditorPanel editor={editor} placeholder={config.token_placeholder} token={token} />
          </TabsContent>
        ))}
      </Tabs>
    </TooltipProvider>
  )
}
