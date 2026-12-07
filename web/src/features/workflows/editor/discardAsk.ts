export function cancelNeedsAsk(dirty: boolean, unchanged: boolean): boolean {
  return dirty && !unchanged
}
