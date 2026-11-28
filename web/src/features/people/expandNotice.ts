import { formatNumber } from '../../patterns/numberFormat'

export function expandNotice(shown: number, total: number, agents: boolean): string {
  const what = agents ? 'people and agents' : 'people'
  return `Showing ${formatNumber(shown)} of ${formatNumber(total)} ${what}. Opening every branch at once would make the chart too wide to read.`
}
