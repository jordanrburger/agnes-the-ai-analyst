#!/usr/bin/env bash
set -euo pipefail
: "${PROJECT:?}" "${ME:?}"; export CLOUDSDK_CORE_ACCOUNT="$ME"; L=us-central1
for ds in dv_general dv_restricted dv_mixed src_hr src_sales src_audit; do bq --project_id="$PROJECT" rm -r -f -d "$PROJECT:$ds" || true; done
TOK=$(gcloud auth print-access-token)
for p in mask_pii_sha mask_fin_default; do
  curl -s -X DELETE -H "Authorization: Bearer $TOK" "https://bigquerydatapolicy.googleapis.com/v1/projects/$PROJECT/locations/$L/dataPolicies/$p" >/dev/null || true
done
for t in $(curl -s -H "Authorization: Bearer $TOK" "https://datacatalog.googleapis.com/v1/projects/$PROJECT/locations/$L/taxonomies" | python3 -c "import sys,json;[print(t['name']) for t in json.load(sys.stdin).get('taxonomies',[]) if t.get('displayName')=='agnes_acl_test']"); do
  curl -s -X DELETE -H "Authorization: Bearer $TOK" "https://datacatalog.googleapis.com/v1/$t" >/dev/null
done
for n in analyst hr finance none shared; do
  SA="agnes-t-$n@$PROJECT.iam.gserviceaccount.com"
  for r in roles/bigquery.jobUser roles/bigquery.readSessionUser; do
    gcloud projects remove-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role="$r" --condition=None --format=none || true
  done
  gcloud iam service-accounts delete "$SA" --project="$PROJECT" --quiet || true
done
