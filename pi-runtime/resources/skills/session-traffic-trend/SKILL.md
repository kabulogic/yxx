# session-traffic-trend

## Purpose

Compare today's session list with the team's previous three days of session traffic and produce optimization actions.

## Inputs

- canonical current-session records
- `operator_id`
- business date and team
- previous three days of session traffic from `query_business_data`

## Workflow

1. Confirm that today's session records passed validation.
2. Query the previous three days within the authorized team scope.
3. Use the deterministic traffic trend calculation.
4. Rank sessions that need attention and produce up to three actions.

## User response

Show the overall trend, focus sessions, and recommended actions. Keep query details and intermediate calculations out of the card.
