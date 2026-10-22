import { FileSpreadsheet, FileText, History, Image, Puzzle } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AskBar, type AskSuggestion } from '../../patterns'
import { askInChat, openChatTool, type ChatTool } from '../../patterns/askHandoff'
import { toast } from '../../patterns/toast'

export { askInChat }
import { PINS_KEY, type HomeSummary, type homeDashboardApi } from './api'
import {
  agentResults,
  dayOrder,
  isResumableChat,
  personalSuggestions,
  type DaySignals,
  type LastChat,
} from './model'

export const PROMPTS_SHOWN = 3

const MAX_FILES = 8

const MAX_FILE_BYTES = 20 * 1024 * 1024

const PICK_ACCEPT: Record<string, string> = {
  data: '.csv,.tsv,.json,.parquet,.xlsx,.xls',
  media: 'image/*,.pdf,.txt,.md,.doc,.docx,.ppt,.pptx,.json',
}

const TOOLS: { id: ChatTool; label: string; hint: string; icon: ReactNode }[] = [
  {
    id: 'data',
    label: 'Data file',
    hint: 'CSV, Parquet, Excel',
    icon: <FileSpreadsheet size={16} />,
  },
  {
    id: 'media',
    label: 'Image or document',
    hint: 'Or paste or drop one here',
    icon: <Image size={16} />,
  },
  { id: 'artifact', label: 'Artifact', hint: 'A page you can read', icon: <FileText size={16} /> },
  {
    id: 'store',
    label: 'Skill, agent or plugin',
    hint: 'Lands in your Plugins',
    icon: <Puzzle size={16} />,
  },
  {
    id: 'existing',
    label: 'Previous upload',
    hint: 'From another conversation',
    icon: <History size={16} />,
  },
]

declare global {
  interface Window {
    agnesSessionsSeen?: { at: number; promise: Promise<unknown> } | null
  }
}

const RAIL_WAIT_MS = 800

export const RECENT_CHATS_KEY = ['home-dashboard', 'recent-chats'] as const

export async function recentChats(): Promise<LastChat[]> {
  if (!window.agnesSessionsSeen) await new Promise((done) => setTimeout(done, RAIL_WAIT_MS))
  const seen = window.agnesSessionsSeen
  if (!seen) return []
  const list = await seen.promise.catch(() => null)
  if (!Array.isArray(list)) return []
  return (list as LastChat[]).filter(isResumableChat)
}

export function Composer({
  brand,
  client,
  summary,
  day,
}: {
  brand: string
  client: ReturnType<typeof homeDashboardApi>
  summary: HomeSummary
  day?: DaySignals
}) {
  const [value, setValue] = useState('')
  const [asking, setAsking] = useState(false)
  const [files, setFiles] = useState<{ id: string; file: File; preview?: string }[]>([])
  const previews = useRef(new Set<string>())
  useEffect(() => {
    const urls = previews.current
    return () => {
      urls.forEach((url) => URL.revokeObjectURL(url))
      urls.clear()
    }
  }, [])
  const addFiles = (list: File[]) => {
    const oversize = list.filter((file) => file.size > MAX_FILE_BYTES)
    if (oversize.length > 0)
      toast.warning(
        oversize.length === 1
          ? `${oversize[0]?.name || 'That file'} is over the 20 MB attachment limit.`
          : `${oversize.length} files are over the 20 MB attachment limit.`,
      )
    const known = new Set(files.map((item) => item.id))
    const fresh: { id: string; file: File }[] = []
    for (const file of list) {
      const id = `${file.name}-${file.size}-${file.lastModified}`
      if (file.size > MAX_FILE_BYTES || known.has(id)) continue
      known.add(id)
      fresh.push({ id, file })
    }
    const room = Math.max(0, MAX_FILES - files.length)
    if (fresh.length > room)
      toast.warning(`Up to ${MAX_FILES} files per question. The first ${MAX_FILES} are attached.`)
    const kept = fresh.slice(0, room).map((item) => {
      if (!item.file.type.startsWith('image/')) return item
      const preview = URL.createObjectURL(item.file)
      previews.current.add(preview)
      return { ...item, preview }
    })
    if (kept.length > 0) setFiles([...files, ...kept])
  }
  const send = (text: string) => {
    setAsking(true)
    void askInChat(
      text,
      files.map((item) => item.file),
    ).then((sent) => {
      if (!sent) setAsking(false)
    })
  }
  const generic = useQuery({
    queryKey: ['home-dashboard', 'suggestions'],
    queryFn: client.suggestions,
    staleTime: 5 * 60_000,
  })
  const pins = useQuery({ queryKey: PINS_KEY, queryFn: client.pins })
  const chats = useQuery({ queryKey: RECENT_CHATS_KEY, queryFn: recentChats })
  const personal: AskSuggestion[] = personalSuggestions({
    pins: pins.data?.pins ?? [],
    results: agentResults(summary.schedules),
    chats: chats.data ?? [],
    day,
  })
  const fallback: AskSuggestion[] = dayOrder(generic.data ?? []).map((item) => ({
    id: item.id,
    label: item.label,
    reason: item.description || 'Suggested',
    tone: 'neutral',
  }))
  return (
    <AskBar
      label={`Ask ${brand}`}
      placeholder={`Ask ${brand} anything…`}
      value={value}
      onChange={setValue}
      onSend={send}
      asking={asking}
      suggestions={[...personal, ...fallback].slice(0, PROMPTS_SHOWN)}
      suggestionsLoading={
        pins.isPending || chats.isPending || (generic.isPending && personal.length < PROMPTS_SHOWN)
          ? PROMPTS_SHOWN
          : 0
      }
      addMenu={TOOLS.map((tool) => ({
        id: tool.id,
        label: tool.label,
        hint: tool.hint,
        icon: tool.icon,
        accept: PICK_ACCEPT[tool.id],
        onSelect: () => openChatTool(tool.id, value),
      }))}
      attachments={files.map((item) => ({
        id: item.id,
        name: item.file.name,
        size: item.file.size,
        type: item.file.type,
        previewUrl: item.preview,
      }))}
      onFiles={addFiles}
      onRemoveAttachment={(id) =>
        setFiles((current) =>
          current.filter((item) => {
            if (item.id === id && item.preview) {
              URL.revokeObjectURL(item.preview)
              previews.current.delete(item.preview)
            }
            return item.id !== id
          }),
        )
      }
    />
  )
}
