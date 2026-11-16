import {
  BetweenHorizontalEndIcon,
  BetweenVerticalEndIcon,
  Grid2x2XIcon,
  Heading1Icon,
  Heading2Icon,
  Heading3Icon,
  ImageIcon,
  ListChecksIcon,
  ListIcon,
  ListOrderedIcon,
  FunctionSquareIcon,
  PiIcon,
  PilcrowIcon,
  QuoteIcon,
  SeparatorHorizontalIcon,
  SquareCodeIcon,
  TableColumnsSplitIcon,
  TableIcon,
  TableRowsSplitIcon,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import type { BlockId, TableActionId } from './blocks'

export const BLOCK_ICON: Record<BlockId, ReactNode> = {
  text: <PilcrowIcon aria-hidden size={16} />,
  h1: <Heading1Icon aria-hidden size={16} />,
  h2: <Heading2Icon aria-hidden size={16} />,
  h3: <Heading3Icon aria-hidden size={16} />,
  bullet: <ListIcon aria-hidden size={16} />,
  ordered: <ListOrderedIcon aria-hidden size={16} />,
  task: <ListChecksIcon aria-hidden size={16} />,
  quote: <QuoteIcon aria-hidden size={16} />,
  codeBlock: <SquareCodeIcon aria-hidden size={16} />,
  table: <TableIcon aria-hidden size={16} />,
  image: <ImageIcon aria-hidden size={16} />,
  formulaInline: <PiIcon aria-hidden size={16} />,
  formulaBlock: <FunctionSquareIcon aria-hidden size={16} />,
  divider: <SeparatorHorizontalIcon aria-hidden size={16} />,
}

export const TABLE_ICON: Record<TableActionId, ReactNode> = {
  addRow: <BetweenHorizontalEndIcon aria-hidden size={16} />,
  addColumn: <BetweenVerticalEndIcon aria-hidden size={16} />,
  deleteRow: <TableRowsSplitIcon aria-hidden size={16} />,
  deleteColumn: <TableColumnsSplitIcon aria-hidden size={16} />,
  deleteTable: <Grid2x2XIcon aria-hidden size={16} />,
}
