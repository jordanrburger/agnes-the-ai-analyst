# Pilot a daily data-freshness alert

Use this procedure to set up an alert for late data. The pilot runs for seven days.

## What freshness means

Freshness is the age of the newest data in a data set. A data set is stale if its newest data is too old. A stale data set gives wrong numbers in a dashboard. People can make a wrong decision from these numbers. The team has 12 data sets. Each data set must load by 09:00 each day.

## How the alert works

The system checks all 12 data sets at 09:00. The grace period is 30 minutes. The grace period is the extra time after the deadline. If a data set has no new data at 09:30, the system sends an alert. The alert names the late data set. The system sends the alert to each recipient.

## How to set it up

Do the steps in order.

1. Open the alert settings.
2. Set the deadline to 09:00.
3. Set the grace period to 30 minutes.
4. Add each recipient. Enter one email address for each person.
5. Press Send test. The system sends a test alert.
6. Open the delivery log. Make sure that each recipient has the test alert.
7. If the test alert does not arrive, correct the email address. Then do step 5 again.

## Warning

**WARNING:** Suppress the alert before planned maintenance starts.

Maintenance can delay a load. If you do not suppress the alert, the system sends a false alert. An alert is not proof of data loss. If you get an alert, check the data set before you act.

## Pilot results

The pilot ran for seven days. The system made 84 checks. It sent six alerts. Four alerts showed a real late load. Two alerts came during planned maintenance. Half of the alerts arrived within two minutes.

| Measure | Result |
|---|---|
| Data sets watched | 12 |
| Checks made | 84 |
| Alerts sent | 6 |
| Real late loads | 4 |
| Alerts during planned maintenance | 2 |
| Median delivery time | 2 minutes |
