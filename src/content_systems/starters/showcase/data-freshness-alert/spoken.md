# Pilot a daily data-freshness alert

This piece covers a short pilot of a daily alert. The alert tells a team when its data arrives late. It goes through five things in order. They are what freshness means, how the alert works, the setup, one warning and the results.

## What freshness means

Let us start with the idea behind the alert. Freshness is how recently a dataset received new data. Old data is a problem because a chart looks just as sure of itself when its data is stale.

In this pilot, the team watches 12 datasets. Each one should load by 09:00 every morning.

## How the alert works

So that is what the alert watches. Here is how it decides when to speak up. Every morning at 09:00, it checks all 12 datasets. Then it waits a grace period of 30 minutes.

A dataset that loads at 09:12 stays quiet, because it arrives inside the grace period. A dataset that still has no new data at 09:30 sends a message to the team.

## How to set it up

Now you know how the alert decides, so here is how to set it up. It takes one person a few minutes, in four steps done in order.

1. First, set the deadline to 09:00 and the grace period to 30 minutes.
2. Second, add the people who should get the messages.
3. Third, send a test alert and check that it arrives.
4. Fourth, open the delivery log and confirm that the test went out.

## Warning

Before you rely on the alert, there is one thing to watch for. Planned maintenance makes data arrive late on purpose, and the alert fires anyway. Pause the alert for the maintenance window to avoid false alarms. Also remember that an alert means late data, and it does not prove that you lost any data.

## Pilot results

That brings us to what happened during the pilot. The alert ran for seven days and made 84 checks across the 12 datasets. It sent six alerts. Four of them caught real late loads.

The other two came during planned maintenance, so a pause would have stopped them. Half of all alerts arrived within two minutes. In short, the pilot watched 12 datasets, made 84 checks and sent six alerts.

| Measure | Result |
|---|---|
| Data sets watched | 12 |
| Checks made | 84 |
| Alerts sent | 6 |
| Real late loads | 4 |
| Alerts during planned maintenance | 2 |
| Median delivery time | 2 minutes |

To sum up, the alert works and needs one fix. Pause it during planned maintenance, and it speaks up only when data really runs late.
