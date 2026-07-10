# User Guide

## 1. Sign In

- Open the web console.
- Use an operator account created by the seed script or an administrator.
- If TOTP is enabled, enter the six-digit code after password validation.

## 2. Import Catalog Data

- Go to `Imports`.
- Upload a CSV, TSV, TXT, XLS, or XLSX catalog file.
- Review detected encoding, delimiter, columns, and Shopify format detection.
- Start the import batch and wait for row and product counts to populate.

## 3. Review Products

- Open `Products` to inspect catalog rows now stored in the platform.
- Use statuses and content scores to identify weak or incomplete content.

## 4. Generate Drafts

- Create generation jobs from the backend workflow or automation rules.
- Monitor `Generation Jobs` for status, completion, and failures.
- Draft results appear in `Drafts`.

## 5. Approve or Reject Drafts

- Open `Drafts` to review generated field content.
- Approve fields that should become the current product value.
- Reject or edit drafts that require operator correction.
- Approved content becomes eligible for export or Shopify push.

## 6. Run Quality Controls

- `Audit Summary` provides score and issue coverage.
- `Audit Issues` lists field-level problems.
- `Duplicates` highlights possible merge or review candidates.
- `Handle Issues` and `Handle Changes` track SEO slug quality and collision recovery.

## 7. Export Approved Data

- Open `Exports` to monitor export jobs and validation results.
- Use exports when you need a controlled CSV handoff or a Shopify import-ready file.

## 8. Push to Shopify

- Ensure the target store is connected in `Stores`.
- Push only approved content.
- Track writeback activity in `Push Jobs`.

## 9. Configure AI and Rules

- `Models` and `Providers` manage inference backends and health.
- `Templates` and `Guidelines` manage prompt logic and brand constraints.
- `Smart Worker Rules` and `Runs` manage scheduled autonomous checks and drafting.

## 10. Observe the System

- `Reports` for metrics and chart data
- `Activity` for the mutation audit trail
- `Settings` for stored operational configuration
- `Notifications` for user-targeted events
- `Queues` for worker and backlog visibility
