### Fixed

- The BigQuery setup docs now list every role the service account needs: `roles/bigquery.readSessionUser` on the billing project was missing (without it, registering a remote table fails on the Storage Read API), and `roles/serviceusage.serviceUsageConsumer` is needed when the service account comes from another Google Cloud project. The `USER_PROJECT_DENIED` hint and the table precheck error now name the right role and project.
