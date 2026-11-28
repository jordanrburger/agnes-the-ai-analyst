### Fixed

- The BigQuery setup docs now list every role the service account needs: `roles/bigquery.readSessionUser` on the billing project was missing (without it, building a remote table's view fails on the Storage Read API), and `roles/serviceusage.serviceUsageConsumer` on the billing project is needed when the service account lacks `serviceusage.services.use` there, typically one created in another Google Cloud project. The `USER_PROJECT_DENIED` hint and the table precheck error now name the right role and project.
