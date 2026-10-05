# Pilot a daily data-freshness alert

Does your dashboard ever show yesterday's numbers? This pilot sets up a small alert that tells you early.

## What freshness means

Freshness tells you how recent your data is. Think of milk: a carton has a date, and old milk is no good. Data works the same way. When data is stale, your dashboards show old numbers, and you might plan with figures that are wrong. Our team watches 12 datasets, and each one should be ready by 09:00 every morning.

## How the alert works

Each morning at 09:00 the system looks at all 12 datasets. If one is not ready, it waits 30 minutes before it complains. That wait is the grace period. It gives a slow dataset a fair chance to finish. If the dataset is still missing at 09:30, the system sends a message to the people on your list.

## How to set it up

Follow these steps:

1. Open the alert settings and set the deadline to 09:00.
2. Set the grace period to 30 minutes.
3. Add the people who should get the message.
4. Press Send test to send yourself a sample alert.
5. Open the delivery log and check that everyone got it.

## Warning

Pause the alert before planned maintenance. Maintenance can make data late on purpose, and nobody wants a false alarm. Remember that an alert does not mean your data is lost. Most late data simply arrives a little later.

## Pilot results

We ran the pilot for seven days. The alert checked 12 datasets each day, which makes 84 checks. It sent six alerts, and four showed real late loads. Two came during planned maintenance, when we should have paused the alert. Half of all alerts arrived within two minutes.

| Measure | Result |
|---|---|
| Data sets watched | 12 |
| Checks made | 84 |
| Alerts sent | 6 |
| Real late loads | 4 |
| Alerts during planned maintenance | 2 |
| Median delivery time | 2 minutes |
