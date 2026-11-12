import {
  BookOpen,
  ChartLine,
  File,
  FileText,
  Flag,
  NotebookText,
  Table2,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'

const ICON_SIZE = 14

export const SOURCE_ICONS: Readonly<Record<string, ReactNode>> = {
  table: <Table2 aria-hidden size={ICON_SIZE} />,
  metric: <ChartLine aria-hidden size={ICON_SIZE} />,
  glossary: <BookOpen aria-hidden size={ICON_SIZE} />,
  document: <FileText aria-hidden size={ICON_SIZE} />,
  artifact: <File aria-hidden size={ICON_SIZE} />,
  memory: <NotebookText aria-hidden size={ICON_SIZE} />,
  decision: <Flag aria-hidden size={ICON_SIZE} />,
}
