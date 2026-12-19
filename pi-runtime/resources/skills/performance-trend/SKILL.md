# performance-trend

## Purpose

Analyze monthly performance, guarantee completion, risks, and the daily celebration threshold.

## Inputs

- canonical performance records from `data-ingestion`
- `operator_id`
- business date and team
- target configuration from `query_business_data`

## Workflow

1. Confirm that the canonical data passed validation.
2. Use the deterministic performance trend calculation.
3. Explain trend status, guarantee status, risks, and recommended actions.
4. When daily sound waves exceed 300000, call `generate_celebration_image` and then `send_feishu_image_card`.

## User response

Show the conclusion, key indicators, risks, and actions. Keep formulas and intermediate calculations out of the card.
