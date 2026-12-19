# return-gift-potential-fans

## Purpose

Use current-session traffic and fan interaction evidence with the team's previous three days of first-gift data to identify return-gift behavior and potential fans.

## Inputs

- canonical current-session traffic and fan evidence
- `operator_id`
- business date and team
- previous three days of first-gift data from `query_business_data`

## Workflow

1. Confirm data quality and fan identity matching quality.
2. Use the deterministic return-gift calculation.
3. Rank potential fans and generate concise maintenance actions.
4. Mark the result for confirmation when fan identity matching is weak.

## User response

Show the return-gift status, potential fans, evidence summary, and suggested actions. Keep matching details and intermediate calculations out of the card.
