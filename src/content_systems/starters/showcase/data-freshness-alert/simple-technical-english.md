# Pilot a daily data-freshness alert

A data set is fresh when it holds recent data. This pilot tests an alert that tells you when a data set is late.

## What freshness means

Freshness is the age of the newest data in a data set. A data set is stale when that data is too old. Stale data gives wrong numbers in dashboards, because people read old values as current ones. The team has 12 data sets. Each one must load by 09:00 every day.

## How the alert works

The system checks all 12 data sets at 09:00. It then waits for a grace period of 30 minutes. The grace period gives a slow load time to finish. If a data set still has no new data at 09:30, the system sends an alert to each recipient. The alert names the late data set.

## How to set it up

Do these steps in order:

1. Open the alert settings and set the deadline to 09:00.
2. Set the grace period to 30 minutes.
3. Add each recipient with an email address.
4. Press Send test. The system sends a test alert.
5. Open the delivery log and check that each recipient has the test alert.

## Warning

Warning: suppress the alert during planned maintenance. Maintenance can delay a load, and the system then sends a false alert. An alert is not proof of data loss. A late data set is often only late.

## Pilot results

The pilot ran for seven days. The system made 84 checks and sent six alerts. Four alerts showed a real late load. Two alerts came during planned maintenance. Half of the alerts arrived within two minutes.

| Measure | Result |
|---|---|
| Data sets watched | 12 |
| Checks made | 84 |
| Alerts sent | 6 |
| Real late loads | 4 |
| Alerts during planned maintenance | 2 |
| Median delivery time | 2 minutes |
