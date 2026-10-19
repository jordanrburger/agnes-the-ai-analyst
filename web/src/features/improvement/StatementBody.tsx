import { ProseBlock } from '../../patterns/ProseView'

const EMPTY_STATEMENT = '–'

export function StatementBody({ statement }: { statement: string }) {
  return <ProseBlock source={statement.trim() ? statement : EMPTY_STATEMENT} />
}
