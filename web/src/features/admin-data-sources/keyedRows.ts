import { useState } from 'react'

export function useKeyedRows<T>(items: readonly T[], key: (item: T) => string): readonly T[] {
  const signature = items.map(key).join('\u0000')
  const [shown, setShown] = useState({ signature, rows: items })
  if (shown.signature !== signature) {
    setShown({ signature, rows: items })
    return items
  }
  return shown.rows
}
