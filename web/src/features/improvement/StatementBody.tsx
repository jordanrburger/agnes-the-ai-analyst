import { ProseInline } from '../../patterns/ProseView'

const EMPTY_STATEMENT = '–'

export function StatementBody({ statement }: { statement: string }) {
  return <ProseInline source={statement.trim() ? statement : EMPTY_STATEMENT} />
}
