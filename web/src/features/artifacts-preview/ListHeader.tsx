import { SPACE, T, TYPE, rowColumns, type ColumnsMode } from './styles'

export function ListHeader({ columns }: { columns: ColumnsMode }) {
  return (
    <div
      style={{
        ...rowColumns(columns),
        ...TYPE.sectionLabel,
        alignItems: 'center',
        minWidth: 0,
        padding: `${SPACE.sm}px ${SPACE.lg}px`,
        borderBottom: `1px solid ${T.borderLight}`,
        textTransform: 'uppercase',
      }}
    >
      <span>Name</span>
      {columns === 'full' && (
        <>
          <span>Owner</span>
          <span>Access</span>
        </>
      )}
      <span>Edited</span>
    </div>
  )
}
