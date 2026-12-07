import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  ActivityList,
  ConfirmAction,
  StateView,
  type ActivityItem,
  activityText,
} from '../../patterns'
import { Button } from '@keboola/design'
import { computersApi, servicesKey } from './api'
import { isAsleep, type Computer, type ComputerService } from './model'

const isUp = (service: ComputerService) => service.status.toLowerCase().startsWith('up')

export function ServicesSection({ computer }: { computer: Computer }) {
  const client = useQueryClient()
  const [stopping, setStopping] = useState<ComputerService | null>(null)
  const awake = !isAsleep(computer) && computer.status !== 'error'
  const services = useQuery({
    queryKey: servicesKey(computer.id),
    queryFn: () => computersApi.services(computer.id),
    enabled: awake,
    retry: false,
    refetchInterval: 10_000,
  })
  const stop = useMutation({
    mutationFn: (service: ComputerService) => computersApi.stopService(computer.id, service.name),
    meta: { success: 'Service stopped' },
    onSuccess: () => {
      setStopping(null)
      void client.invalidateQueries({ queryKey: servicesKey(computer.id) })
    },
    onError: () => setStopping(null),
  })
  if (!awake)
    return (
      <StateView
        state="empty"
        message="Services run while the computer is awake. Start it to see what is running."
      />
    )
  if (services.isPending) return <StateView state="loading" message="Loading services" />
  if (services.isError)
    return (
      <StateView
        state="failed"
        message={`Could not list the services. ${humanError(services.error)}`}
        action={<Button onClick={() => void services.refetch()}>Try again</Button>}
      />
    )
  if (services.data.length === 0)
    return (
      <StateView
        state="empty"
        message="Nothing is running here. When an agent starts a service, such as a database, it shows up here."
      />
    )
  const items = services.data.map((service): ActivityItem => ({
    id: service.name,
    tone: isUp(service) ? 'running' : 'stopped',
    title: service.name,
    context: service.image,
    outcome: service.status,
    when: service.ports || '—',
    actions: isUp(service)
      ? [{ label: 'Stop', tone: 'danger', onClick: () => setStopping(service) }]
      : undefined,
  }))
  return (
    <>
      <ActivityList
        search={{ text: activityText, noun: { one: 'service', other: 'services' } }}
        label="Services"
        layout="table"
        items={items}
        columns={['Service', 'Status', 'Ports']}
      />
      <ConfirmAction
        open={stopping !== null}
        title={`Stop ${stopping?.name ?? 'service'}?`}
        body="Whatever uses it stops working until an agent starts it again."
        confirmLabel="Stop"
        busyLabel="Stopping…"
        busy={stop.isPending}
        tone="danger"
        onCancel={() => setStopping(null)}
        onConfirm={() => stopping && stop.mutate(stopping)}
      />
    </>
  )
}
