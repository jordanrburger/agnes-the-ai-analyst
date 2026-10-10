#!/usr/bin/env bash
set -euo pipefail
: "${PROJECT:?}" "${ME:?}"; L=us-central1; D="$PROJECT.iam.gserviceaccount.com"
export CLOUDSDK_CORE_ACCOUNT="$ME"
gcloud services enable datacatalog.googleapis.com bigquerydatapolicy.googleapis.com --project="$PROJECT"
for n in analyst hr finance none shared; do
  gcloud iam service-accounts create "agnes-t-$n" --project="$PROJECT" --display-name="Agnes ACL test persona: $n" || true
done
sleep 5
for n in analyst hr finance none shared; do
  SA="agnes-t-$n@$D"
  gcloud iam service-accounts add-iam-policy-binding "$SA" --project="$PROJECT" --member="user:$ME" --role=roles/iam.serviceAccountTokenCreator --format=none
  for r in roles/bigquery.jobUser roles/bigquery.readSessionUser; do
    gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role="$r" --condition=None --format=none
  done
done
for ds in src_hr src_sales src_audit dv_general dv_restricted dv_mixed; do
  bq --project_id="$PROJECT" --location=$L mk --dataset "$PROJECT:$ds" || true
done
bq --project_id="$PROJECT" --location=$L query --use_legacy_sql=false --format=none "
CREATE OR REPLACE TABLE src_hr.employees AS SELECT * FROM UNNEST([
 STRUCT(1 AS id,'Alice Analyst' AS name,'agnes-t-analyst@$D' AS email,'Analytics' AS department,5200 AS salary,'111-11-1111' AS ssn),
 (2,'Hana HR','agnes-t-hr@$D','HR',6100,'222-22-2222'),(3,'Filip Finance','agnes-t-finance@$D','Finance',7300,'333-33-3333'),
 (4,'Nora Nobody','agnes-t-none@$D','Support',3900,'444-44-4444'),(5,'Petr Payroll','petr@example.com','Finance',6800,'555-55-5555'),
 (6,'Eva Engineer','eva@example.com','Engineering',8100,'666-66-6666'),(7,'Karel Kontrolor','karel@example.com','Finance',7700,'777-77-7777'),
 (8,'Lenka Lead','lenka@example.com','Analytics',9000,'888-88-8888')]);
CREATE OR REPLACE TABLE src_sales.orders AS SELECT * FROM UNNEST([
 STRUCT(101 AS order_id,'EU' AS region,120.0 AS amount,'c1@example.com' AS customer_email),
 (102,'EU',80.5,'c2@example.com'),(103,'US',300.0,'c3@example.com'),(104,'US',45.0,'c4@example.com'),
 (105,'APAC',210.0,'c5@example.com'),(106,'EU',99.9,'c6@example.com')]);
CREATE OR REPLACE TABLE src_audit.audit_log AS SELECT * FROM UNNEST([
 STRUCT(TIMESTAMP '2026-09-01 10:00:00' AS ts,'petr@example.com' AS actor,'salary_change' AS action,'id=5' AS target),
 (TIMESTAMP '2026-09-02 11:00:00','karel@example.com','export','orders'),
 (TIMESTAMP '2026-09-03 12:00:00','lenka@example.com','grant','dv_general')]);"
PROJECT="$PROJECT" ME="$ME" python3 "$(dirname "$0")/provision_acl.py"
