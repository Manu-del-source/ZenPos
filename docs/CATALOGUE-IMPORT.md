# Bulk product onboarding and low-stock alerts

Open **Inventory → Import products** using an organization-level account with
products.view and products.create. Export additionally requires products.update.
Platform accounts without an organization and branch-only roles cannot run
organization-wide batches.

Download the template and fill the rows, saving as UTF-8 CSV:

```csv
name,sku,barcode,price,cost_price,unit_abbreviation,low_stock_threshold,track_inventory,is_active
Rice 1kg,RICE-1,000123456,120.50,90.25,kg,5,true,true
Milk 1L,MILK-1,000123457,100.00,80.00,,10,true,true
```

Preserve leading zeros in barcodes (set that column to text in a spreadsheet).
Name, unique primary barcode, price and cost price are required. Stock unit
abbreviations must already exist in the organization. Other columns are optional
and use catalogue defaults if blank. Upload at most 500 rows (500 KB in the
browser). Validate first, correct every error, and then create. The server
validates again at commit time; no products are created if any row fails.
Existing or archived barcodes and duplicate barcodes in a batch are refused,
including network retries. All products start with zero stock; use the recorded
purchase receiving or branch stock count workflow for initial stock.

The export is a spreadsheet-safe catalogue report (all non-archived products
including inactive entries, primary barcode only). It is not a database backup
or an update/import workflow; cells starting with formula characters are escaped
with an apostrophe. Products without primary barcodes cannot be re-imported
without assigning new unique codes.

**Inventory → Low-stock alerts** shows active, tracked products at/below the
catalogue reorder threshold for the selected accessible branch. It reads
BranchStock rather than the transitional catalogue balance. Uninitialized
branch balances are flagged separately for stock count and migration review.
A missing balance is not a confirmed physical zero. Alerts are in-app only;
there is no new email/SMS notification service.

API:
- POST /api/v2/products/import-csv/ JSON `{csv, dry_run}` (default dry_run true).
  Returns `{dry_run, valid, created, errors}`; HTTP 400 on invalid rows.
- GET /api/v2/products/export-csv/ streams the organization catalogue.
- GET /api/v2/products/low-stock/?branch=UUID&page=1 returns paginated alerts
  with branch_quantity and has_branch_balance, requiring products.view and
  inventory.view for that branch.

## Product details and imports from another system

The Add product form stores product type and up to 20 named text specifications, such as Pages=48, Size=A5, Variant=Ruled and Pack size=12. Keep one product/barcode for each separately sold variant. Category, brand and tax can be selected from existing catalogue masters in the form. The CSV supports optional product_type, pages, size, variant, pack_size and specifications (a JSON object with text values). Common legacy headers such as Product Name, Primary Barcode, Selling Price, Cost Price and Number of Pages are accepted case-insensitively. Download the CSV template for all supported columns. Upload CSV UTF-8 exported from Excel or the previous POS, not an Excel workbook or database backup. Unsupported headers are rejected; stock quantities must be imported through an authorized stock workflow, not catalogue creation. Review validation results before committing. Existing products and stock are never overwritten.

SKU is optional: ZenPOS automatically assigns a unique sequential code using the same allocator as scan registration (for example KAS-48P-0001 when pages are provided). Existing manually supplied codes are preserved, and duplicates are rejected case-insensitively, including duplicates within one CSV. Generated SKUs remain stable when names change. A blank SKU on edit preserves an existing code, or generates a code for an old product without one. Existing untouched products are not backfilled automatically.
