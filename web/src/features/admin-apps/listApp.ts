import type { AppListApp, DataAppRow } from '../data-apps-index/types'
import type { AdminAppRow } from './api'

export function toListApp(row: AdminAppRow): AppListApp {
  return {
    admin: row,
    can_edit: true,
    created_at: row.created_at,
    data_identity: row.data_identity as DataAppRow['data_identity'],
    data_package_ids: [],
    effective_description: '',
    id: row.slug,
    kind: row.kind as DataAppRow['kind'],
    last_deploy_at: row.last_deploy_at,
    last_request_at: row.last_request_at,
    managed: false,
    my_role: 'admin',
    name: row.name,
    opens_total: row.opens_total,
    opens_unique: row.opens_unique,
    owner_email: row.owner_email,
    owner_user_id: '',
    reachable: false,
    repo_mode: '',
    sent_to_me: false,
    service_account: row.service_account,
    slug: row.slug,
    state: row.state,
    state_label: row.state,
    trashed_at: row.trashed_at,
    updated_at: row.last_deploy_at ?? row.created_at,
    url: '',
    usage_tracking: row.usage_tracking,
    visible_as_admin: true,
  }
}
