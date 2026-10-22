import { copyToClipboard } from '@keboola/design'
import { toast } from '../../patterns/toast'
import type { ChatApi } from './api'
import type { HistoryMessage } from './model'
import { maskSecrets } from './secretMask'
import { stepLabels } from './stepLabels'
import { stripTrailerFences } from './trailerFences'

const allMessages = async (client: ChatApi, chatId: string, newestFirst: boolean) => {
  const first = await client.messages(chatId, newestFirst)
  let messages = first.messages
  let cursor = first.nextCursor
  while (cursor) {
    const page = await client.older(chatId, cursor)
    messages = [...page.messages, ...messages]
    cursor = page.nextCursor
  }
  return messages
}

const messageLines = (m: HistoryMessage, speaker: string): string[] => {
  const who = m.role === 'user' ? 'You' : m.role === 'assistant' ? speaker : m.role
  const head = [`## ${who} · ${m.created_at ?? ''}`, '']
  const parts = m.parts ?? []
  if (parts.length === 0) return [...head, stripTrailerFences(m.content ?? '').trim(), '']
  return [
    ...head,
    ...parts.flatMap((part) =>
      part.type === 'text'
        ? [stripTrailerFences(part.text).trim(), '']
        : [
            `<details><summary>tool: ${stepLabels(part.tool, part.args ?? {}).past} (${part.tool})</summary>`,
            '',
            '```json',
            JSON.stringify(maskSecrets(part.args ?? {}), null, 2),
            '```',
            '',
            '</details>',
            '',
          ],
    ),
  ]
}

export const transcriptMarkdown = async (
  client: ChatApi,
  chatId: string,
  title: string,
  speaker: string,
  newestFirst: boolean,
) => {
  const messages = await allMessages(client, chatId, newestFirst)
  return [
    `# ${title}`,
    '',
    `Session: \`${chatId}\``,
    `Exported: ${new Date().toISOString()}`,
    '',
    ...messages.flatMap((m) => messageLines(m, speaker)),
  ].join('\n')
}

export const copyTranscript = async (...args: Parameters<typeof transcriptMarkdown>) => {
  let markdown: string
  try {
    markdown = await transcriptMarkdown(...args)
  } catch {
    toast.warning("Couldn't read this conversation")
    return
  }
  try {
    await copyToClipboard(markdown)
    toast.success('Transcript copied')
  } catch {
    toast.warning("Couldn't copy to clipboard")
  }
}
