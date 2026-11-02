import { GraphRow } from './GraphRow'
import type { FileGraphNode } from './types'

const attrsLine = (node: FileGraphNode): string =>
  [
    ...node.attrs.map((a) => `${a.label} ${a.value}${a.differs_elsewhere ? ' ⚠' : ''}`),
    ...(node.revealed ? ['corrected by an admin'] : []),
  ].join(' · ')

export const NodeList = ({ nodes }: { nodes: FileGraphNode[] }) => (
  <ul className="tw:m-0 tw:list-none tw:p-0">
    {nodes.map((n) => (
      <GraphRow
        key={n.id}
        title={n.title}
        sub={attrsLine(n) || undefined}
        quotes={n.quotes}
        node={n}
      />
    ))}
  </ul>
)
