# LetoBank

<p align="center">
  <img src="contapy/assets/letobank-logo.png" width="180" alt="LetoBank logo">
</p>

A HomeBank-inspired, local-first personal finance dashboard built with **Python, PySide6 and SQLite**. The welcome screen, account ledger and transaction editor are from-scratch PySide6 interpretations of [HomeBank](https://www.gethomebank.org/) — fully interactive, not mockups.

This is totally vibe coding, using first DeepSeek-Harness and then (while on Omarchy) OpenCode. Im not quite sure what I'm doing honestly; I just love Homebank, but a few things I didn't like, so I kind of made this

![LetoBank welcome screen](screenshots/welcome.png)

*(Compact layout at 1500×870: [screenshots/welcome-compact.png](screenshots/welcome-compact.png))*

## HomeBank inspiration

The layout, terminology and dark chrome follow HomeBank: grouped accounts with **Reconciled / Cleared / Today / Future** columns, the total and time charts, the Scheduled / Future / Remind strip and a compact **Budgets** panel at the bottom, and a separate **account ledger** window with filters, running balances and status icons. Everything is implemented independently in Python/PySide6; this is not the HomeBank codebase and is not affiliated with the HomeBank project.

The account **Ledger**, the **Transaction editor**, the **Reports** window and the full **Budgets** window are implemented as separate windows, like HomeBank's own windows; the dashboard also embeds a compact budgets panel next to the scheduled strip. The current build uses its own SQLite store; opening HomeBank `.xhb` files or importing QIF/OFX/QFX is not implemented yet.

## Transaction editor

![LetoBank transaction editor](screenshots/transaction.png)

The editor follows HomeBank's transaction dialog: **Expense / Income / Transfer** tabs, date and signed amount with currency code, account, payment mode, number, payee, category, status icons, memo and tags. The active tab uses the **emphasis** weight from Visuals. Payee, category, payment and tags are editable with type-to-search completion. Typed text is kept unless it exactly matches an existing value; partial suggestions are applied only when you explicitly pick one, so a new payee or category is not silently replaced. The category field keeps the cursor at the insertion point without selecting its text, so typing continues to append even when autocomplete finds no match. Selecting or typing a payee automatically pre-fills the **Category** with that payee’s most-used category for the current Expense or Income type when the category is still empty or **Uncategorized**; a category you chose or one loaded from an existing transaction is never overwritten. A transaction can also be split across multiple categories with the **Split…** row.

Keyboard-first behaviour:

- **Enter** saves from any field (including an open completion popup).
- **Tab / Shift+Tab** moves through the form; info buttons are skipped.
- **Alt+E / Alt+I / Alt+T** or **Ctrl+E / Ctrl+I / Ctrl+T** switch Expense / Income / Transfer.
- **Ctrl+0…5** set None / Flag / Cleared / Reconciled / Remind / Void.
- **Ctrl+R** marks the transaction being edited as reconciled.
- **Escape** cancels.

Transfers create two linked transaction legs (one per account) and are deleted together. Both legs always carry the `transfer` tag; extra tags are allowed, but the transfer tag cannot be removed while the transaction remains a transfer. Existing transfers are tagged automatically. When an **Income** transaction is switched to **Transfer**, the direction is reversed so the income account becomes the receiving account.

## Importing bank CSVs

![CSV import preview](screenshots/import.png)

CSV import auto-detects HomeBank-style English and Spanish headers, ignores accents and punctuation, and previews the mapped rows before importing. **Date, Amount and Memo are required.** In the **Header mapping** grid, only those three necessary fields are visible by default on a single row (Date, Amount, Memo), each as an editable dropdown; required fields stay visible even when unmapped so unknown headers can still be corrected. All optional mappings — Payee, Payment, Number, Category, Tags, Source, Account, Status and the status flags — are hidden by default and revealed with **Show optional fields**; hidden mappings that were auto-detected still apply to the import. The supplied bank file maps like this:

| File column | LetoBank field |
|---|---|
| Fecha | Date |
| Importe | Amount |
| Beneficiario | Payee |
| Memo | Memo |
| Pago | Payment |
| Número | Number |
| Categoría | Category |
| Etiquetas | Tags |

Pick the target account in the dialog. When `Beneficiario` is blank, tick **Use Memo as payee** to make the bank description searchable as the payee while keeping the memo; it is off by default. This exact file imports as 70 transactions totalling 35,038.47; a fixture test locks that behaviour in.

Mappings are remembered automatically. After an import, the current field mapping is saved under a signature of the file's headers (column order, case and accents are ignored). The next file with the same header set opens with **Saved mapping loaded for these columns** and the dropdowns already set. Changing any dropdown and importing updates the saved profile.

**Several documents at once.** The CSV, Airbnb, Banamex, Nubank and Mercado Pago importers accept multiple files. Select several Mercado Pago statements, Nubank statements, Airbnb exports, Banamex statements or plain CSVs; they are combined into one preview when their columns match. A document with different columns is rejected by name, so formats are never mixed silently. Booking still asks for its Booking and Sabee pair.

### Airbnb exports

**File → From Airbnb…** (also in the toolbar's account-actions menu and under **Tools**) is the single Airbnb importer, based on `airbnb_csv_transform4.py`, and opens the normal import preview. It groups rows by confirmation code, drops `Payout` rows, and splits each reservation into reservation, cleaning-fee and service-fee rows; other transaction types become their own rows. The reservation row absorbs discounts and rounding so each group sums exactly to the source `Monto`. Every memo includes the guest name, each reservation's generated rows stay together, and the newest dates come first. The result uses the English CSV headers.

### Booking payouts and Sabee reservations

**File → From Booking…** asks for two files: the Booking finance/payout CSV and the Sabee reservation CSV. It merges them on the Booking number / Sabee Channel ID, adds the Sabee room name to each memo, and unpivots the amount columns (`Amount`, `Commission`, `Payments Service Fee`, VAT and withholding, plus `Final amount`/`Commission amount`/`Payment fee` when present) into one row each. Dates come from `Checkout`/`Departure`; reservations without a matching Sabee room are labelled `Sin habitación`. The result matches the output of the original `tui_consolidator.py` script.

### Banamex statements

**File → From Banamex…** converts a saved Banamex HTML statement and opens the same import preview. It reads the statement's transactions table, converts `08 Nov` dates to ISO using the year from the statement header (rolling December into the previous year for January statements), and cleans up `Concepto de pago`/`Referencia` descriptions. Rows whose amount says **En proceso** are marked **En proceso** in the preview's **Status** column and imported with the **Remind** status, so pending card holds stand out and can be followed up when they settle. The result matches the original `banahtml.py` script, with that pending-row handling added.

### Mercado Pago statements

**File → From Mercado Pago…** accepts a text-based Mercado Pago credit-card PDF, the raw Mercado Pago CSV export (`TRANSACTION_DATE`, `TRANSACTION_AMOUNT`, `FEE_AMOUNT`, `SETTLEMENT_NET_AMOUNT`, …), or a saved **Actividad** HTML page such as `Actividad.html`.

For PDFs it extracts the **Movimientos** section, converts `DD/MM` dates to ISO
using the year from the statement header (rolling December into the previous
year for January statements), skips the opening **Saldo al corte** balance, and
keeps installment labels such as `8 de 9` in the memo. Purchases are shown as
positive charges and payments or credits as negative ones. When the target is a
credit-card account, LetoBank stores the opposite sign internally so reports
count purchases as expenses. PDFs that contain no Mercado Pago transactions —
for example a loan contract stored in the same folder — are skipped with a
notice, so the valid files still import.

For a saved **Actividad** HTML page, LetoBank reads the activity data embedded in the page instead of rendering its tables. Each stored item becomes a standard import row: the local transaction date comes from the page's date group (with year rollover handled through `creationDate`), `Beneficiario` uses the item title (merchant or sale), `Memo` joins the title, description, Mercado Pago account type and payment/operation text, and `Pago` is **MercadoPago**. Amounts keep the activity page's spending/income signs directly — purchases negative, sales and refunds positive — so they are not inverted for credit-card accounts. Rejected operations are imported as **Voided**; pending ones keep **En proceso**. The saved page only contains the activity rows loaded at save time (the sample page includes the first 25 of 180 operations), so load more activity before saving if you need the remaining rows. HTML import is also available to **Account → Match Document → Mercado Pago…**.

For the CSV export each transaction becomes an amount row, plus a separate fee
row when `FEE_AMOUNT` is nonzero. Payouts and fees stay negative, payouts without
a detail are labelled **Retiro**, the memo joins `SOURCE_ID`, `SALE_DETAIL`,
`POI_ID` and `EXTERNAL_REFERENCE` when present (fee rows add **Comisión**), and
`STORE_NAME` adds the tags **antillas** / **six**. Payment is set to
**MercadoPago**. The import note shows the resulting net and flags a mismatch
against the export's settlement total.
A CSV already converted by the standalone `mercadopago_csv_transform.py` script
(columns `date, payee, category, …`) imports through the normal CSV preview.

### Nubank statements

**File → From Nubank…** accepts one or more **Nubank México credit-card PDF
statements**. It reads the transaction table, converts `04 NOV 2026` dates to
ISO, strips the `| RFC:` suffix from the merchant, and keeps extra lines such as
`Tarjeta virtual **** 9613` or `Abono (Transferencia SPEI)` at the end of the
memo. Purchases stay positive and payments or credits stay negative in the
preview, matching the statement. When imported into a **Nu credit-card
account**, LetoBank stores the opposite sign internally so reports treat
purchases as expenses and the card ledger displays them as positive charges.

The importer shows the statement period and card ending in the import note and
compares the parsed rows with the statement's **Total de cargos** / **Total de
abonos**. If the totals differ, it warns you before opening the preview so you
can review the rows. A payment that matches an existing transfer in the card
account is marked **Transfer match** and left unchecked, so only the charges are
imported.

### Import source column

Every imported row records its origin in the ledger's **Source** column:

| Import | Source |
| --- | --- |
| CSV | `CSV` |
| Airbnb | `Airbnb` |
| Booking | `Booking` |
| Banamex | `Banamex` |
| Nubank | `Nubank` |
| Mercado Pago | `Mercado Pago` |
| LetoBank GO phone sync | `LetoBank GO` |

The column is searchable and sortable, and is independent of **Tags**, so a row
can have `food groceries` as tags and `Airbnb` as its source. Editing, bulk
edits, templates and rules do not change the source. Older databases that used
permanent `src…` tags are migrated automatically on open: the marker becomes the
Source value and is removed from the tag list.

### Pre-import backups and reverting

Every import from the main window writes a full database copy to
`import-backups/` beside the active database before any transactions are
inserted. The file name includes the source name and timestamp. If the backup
cannot be written, the import is cancelled. Backups are kept so you can restore
one manually if needed.

The last main-window import is remembered per database.
**File → Import Transactions → Revert Last Import…** deletes only the
transactions created by that import, after a confirmation that also shows the
pre-import backup path. A second full backup is written immediately before the
revert, so even edits made after the import can be recovered. The revert removes
split children and both legs of a transfer if an imported row was later
converted. Categories or accounts created by the import are left in place;
restore either backup for a complete rollback. Imports started from inside an
account ledger also write a pre-import backup, but those are reverted with the
ledger's **Ctrl+Z**.

### Duplicate rows

Click any preview column header to sort the rows — **Amount** sorts numerically and **Date** chronologically; click again to reverse the order. Sorting is visual only, so the row checkboxes stay attached to their original transactions.

The preview checks every valid row against the transactions already in the target account and marks matches with **Duplicate** in the Status column. This includes **voided** transactions, so re-importing a bank row that already exists still flags it as a duplicate; tick the row manually if you deliberately want another copy. The check uses the **memo as the primary field**, together with the date and amount to avoid flagging recurring payments that share a description. Memo matching ignores case, accents and punctuation, and ignores leading zeros in numeric references. That means `PAGO INTERBANCARIO AUT 0034798` and `PAGO INTERBANCARIO AUT 34798` are treated as the same payment. Rows with no memo fall back to payee + date + amount. Memo matching also recognises bank reference wrappers: when one normalised memo is a specific contiguous part of the other, such as `MERCADOPAGO *PAMAR MAG 2105031W3` inside `0000000000082123 MERCADOPAGO *PAMAR MAG 2105031W3 AUT. 1641516`, they count as the same payment. Different authorization numbers remain distinct. When **Apply automatic assignment rules** is checked, the preview also compares the post-rule payee and memo, so a rule that rewrites a bank description still recognizes the already-stored row on the next import; ticking the option refreshes the duplicate check. Each account can optionally enable a **date window** in **Edit Account → Duplicates**; with it on, the same memo (or payee) and signed amount within the chosen number of days is also marked **Duplicate**. In addition, transactions with an absolute amount of **0.05 or less** and the same memo are always marked **Duplicate**, even when the date or a few cents differ. On the same date, a matching memo with an amount within **0.90 (ninety cents)** of an existing row is also marked **Duplicate** — for example `5,259.99` matches `5,260.00` when the memo is the same. Matching is occurrence-aware: each existing ledger row can mark at most one incoming row as a duplicate, and rows inside the same import file never mark each other. Repeated identical valid transactions therefore all stay checked unless there are enough separate matching rows already in the ledger to account for them.

Credit-card statement payments are also checked against **existing transfers** in the same card account. An exact amount within five days is marked **Transfer match** and starts unchecked, so importing a statement does not duplicate a payment you already recorded as a transfer. Tick it only if you deliberately want a second copy.

Every row has an **Import** checkbox. Duplicate rows and pending / **En proceso** rows start **unchecked**; only specifically ticked pending rows are imported, and they keep their Remind status. This applies to every importer because all of them normalise to CSV and go through the same preview. Other rows start checked, so importing the same statement twice only adds the new rows. Tick a duplicate to import it anyway, or untick any other row to leave it out. Select several rows with **Ctrl/Shift-click**, then press **Space** to toggle their checkboxes or use the **Uncheck selected** button. Right-clicking the preview offers **Check selected**, **Uncheck selected**, **Check all** and **Uncheck all**. The Import button is disabled when no rows are selected. The check is per account and compares incoming rows against separate transactions already in the database; repeated rows within one CSV are never treated as duplicates of each other. One existing ledger row counts as a duplicate for only one incoming row, so a file with eight identical valid deposits imports all eight when none are in the ledger, or only the unmatched remainder when some already exist. The import summary reports both unchecked duplicates and unreadable rows.

**Apply automatic assignment rules** is checked by default, so every selected row runs through the rules from **Manage → Rules…** before it is stored. Untick it to import the bank's original payee, category, payment and tags untouched. Existing transactions are never changed by either choice.

Newly imported transactions are marked with a green **NEW** badge in the
ledger's Payee column; transactions received from LetoBank GO get a blue
**GO** badge, and rows changed during the session get an amber **EDIT** badge.
The badges are visual only: they are not stored in the database, and they
disappear when LetoBank is closed or restarted.

### Matching a document to an account

In an account ledger, **Account → Match Document** offers the same document
sources as importing: **CSV**, **Airbnb**, **Booking**, **Banamex**, **Nubank**
and **Mercado Pago**. The existing converters and standard import field names
are reused, but the importer stops before `DataStore.import_csv()`.

The match preview pairs statement rows one-to-one with ledger transactions in a
user-selected, inclusive date range. A pair requires the same absolute amount
within 0.005. Candidates are ranked by amount difference, same-sign preference,
date distance, then payee/memo similarity; credit-card sources are inverted for
credit-card accounts. Each row shows the statement and ledger dates, amounts,
descriptions, status, amount delta, day delta and the match reason. Unmatched
statement rows stay visible, and a match can be unchecked.

Nothing is written while the preview is open. **Apply matches** marks checked
ledger rows **cleared**, or **cleared and reconciled** when the option is ticked.
It never creates or deletes transactions, writes an activity-log entry, and is
undoable with **Ctrl+Z**. Importing unmatched rows is intentionally a separate
follow-up.

## Account ledger

![LetoBank account ledger](screenshots/ledger.png)

Double-click an account (or press `Ctrl+L`) to open its ledger. It follows HomeBank's account window: date/last-import/type/status filters, a search box, newest activity first with a running balance per row, columns for category, **tags**, **source**, **number** (cheque, invoice or reference), **memo** (uncategorized rows show **Uncategorized** in red, missing payees and untagged rows show **“(no payee)”** and **“Untagged”** in red, transfer legs show **Transfer** in gray and a `source->target` label such as `MercadoALMA->prestamo1` in the Tags column, and voided rows use gray category labels), shared **Status** column icons for cleared/reconciled/remind/flag/void, reconciled–cleared–today–future balances, and Add / Inherit / Edit / Delete / **Apply Template…** actions. Drag any ledger column header left or right to reorder the columns; the order is remembered per database, and **View → Columns → Reset Column Order** restores the default order. Use **View → Columns** to show or hide ledger columns; visibility is remembered too. Every ledger column header shows its shortcut number in brackets — `Date[1]`, `Payee[2]`, `Category[3]`, `Tags[4]` and so on through `Memo[11]` — and while the ledger table has focus, pressing that column's key hides or shows it: `1`–`9` for columns 1–9, `0` for column 10 (Balance) and `-` for column 11 (Memo). These column shortcuts exist only in the LedgerWindow, never while typing in the search box or in other windows. **View → Combine Income and Expense** switches the two amount columns to one signed **Amount** column, with expenses in red and income in green. Select rows to mark them cleared or reconciled, or to toggle remind, flag and void. **Apply Template…** (or **Ctrl+T**; also in the right-click menu) opens the saved template library and applies the chosen template's Payee, Category, Payment, Tags and Status directly to the selected transactions without any matching conditions; type to filter, use **↑/↓** to move the highlighted template and **Enter** to apply it. Payee, Category, Payment and Tags each have an Overwrite option, blank fields are skipped, Tags can fill, append or replace, and Status can replace the transaction's cleared/reconciled/remind/flagged/voided state. The memo is never changed by templates. Select two or more rows and the ledger highlights unselected transactions whose amount exactly matches their total. The action bar shows an amber **“Alt+V voids N highlighted rows · reconciles M selected rows”** note; press **Alt+V** to void the highlighted live rows and mark the selected rows reconciled. If the only match is already voided, it is still highlighted and the action becomes **Reconcile Selected**, which only reconciles the selection. Selecting a single row is the inverse. The single-row highlight is on by default; press **Alt+H** to turn it off. It starts in **Exact amount (one-to-one)** mode, highlighting individual same-magnitude rows within ±35 days and ignoring the sign so a $600 charge matches a $600 payment. **Tools → Subset sum (current)** switches to combinations from the 7 days before whose amounts sum exactly to the selected row. **Tools → Exact match options…** configures the one-to-one mode: the ± day window, whether voided transactions are included, whether the sign must match, and optional memo, payee, category, payment, tags or number matching. These options are remembered for the database. The last mode used is also remembered. When matches are reported, a **Show matches** button beside the note filters the ledger to only those matched transactions; it changes to **Clear filter** and restores the full list when clicked again. The search is read-only. **Tools → Probable duplicates…** opens a separate group list of rows with the same absolute amount, a specific matching memo prefix and dates within ±7 days; opposite signs are included because Banamex sometimes reverses the same charge, and transfers or split lines are skipped. Select a group or individual rows to edit, void/unvoid, mark cleared, mark reconciled, or select them back in the ledger. Voided rows stay visible in the ledger but are excluded from balances, reports, charts, future/remind lists and unreconciled alerts. Voided, cleared and reconciled statuses are mutually exclusive: voiding a transaction clears both cleared and reconciled, while marking it cleared or reconciled removes void. Selecting voided rows still includes their amounts in the selected sum; account totals continue to exclude them. Press **Ctrl+Z** to undo the last ledger change; the **Edit** menu names the action that will be reverted, and up to 50 steps are kept. Click a column header to sort the ledger — **Amount** and **Balance** sort numerically, **Date** chronologically and text columns alphabetically; click again to reverse. The selected transaction stays selected, keeps its current row and is scrolled back into view. Rows imported in the current session show a green **NEW** badge; transactions received from LetoBank GO show a blue **GO** badge; rows changed in any way show an amber **EDIT** badge, and all disappear when the app closes. Split parents keep their child rows together while sorting. After editing, the saved transaction is reselected — including the new leg when a transfer is recreated. If the active filters hide it, they stay active and a hint explains that the changed row is hidden; if the edit moved it to another account, the matching account ledger opens with the transaction selected. **Ctrl+R** reconciliation keeps the same selection when the row remains visible and otherwise leaves the active filter in place. **Ctrl+C** copies the selected transaction(s), **Ctrl+Shift+V** pastes them into the current account (including another account ledger), **Ctrl+V** toggles void, **Ctrl+B** toggles remind, **Ctrl+Shift+C** copies the selected memo text, **Ctrl+Shift+A** copies the selected amount(s) as plain numbers with thousands separators such as `-1,234.56`, and **Ctrl+Shift+S** copies the selected transaction's unique database ID number (one ID per line for multiple selected rows) — distinct from the optional user-entered Number/cheque reference column. Press **Ctrl+Up** or **Ctrl+Down** to move the selected transaction(s) up or down within their own day (also available as **Edit → Move Transaction Up/Down**); the custom same-day order is persisted, consecutive same-day rows can be moved together, and rows never cross into another date. Copied transactions keep their date, payee, amount, category, memo, tags, source, payment, number, status and split allocations; transfer legs are not copied. The date filter offers **All date**, **This month**, **Last month**, **This year**, **Last year** and **Custom range…**, which asks for an inclusive start and end date. A cyan `#4BCCD8` horizontal divider is drawn across the ledger between adjacent rows with different dates, one line per day boundary. The **Last import** filter offers **All transactions** or only the transactions created by the most recent import; the persisted last-import record is used across restarts, session imports take priority, and the tooltip shows how many rows it contains. Click the contextual hint on the right of the action bar to open the last 100 actions performed in that ledger window, newest first, with timestamps; the list is cleared when the window closes.

**Preferences → Ledger windows** chooses how ledgers open: **Tiled** (default) is a regular top-level window that a tiling compositor such as Hyprland can tile; **Floating** keeps a transient ledger above the dashboard. It applies to ledgers opened afterwards, and compositor window rules can still override it.

Select two or more rows and press **Edit** (or **Enter**) to open **Edit N transactions**. Tick Payee, Category, Payment, Number, Tags or Memo to apply that value to the whole selection; Tags can replace the existing values or be appended with **Add to**. Unticked fields keep their current values, and dates, amounts and accounts are never changed. Fields whose selected rows have different values show a **Different values** marker; applying the change asks for confirmation before overwriting them. Transfer legs are skipped so both sides stay in sync.

The ledger opens focused on the last transaction you edited in that account.
If there is none, or that transaction was deleted, it focuses the newest
transaction. A saved date or status filter is cleared when it would hide the
remembered transaction.

- **↑ / ↓** move through transactions; **Home / End** jump to the newest/oldest.
- **Enter** or **E** edits the selection: one transaction opens the normal editor, several open the bulk editor.
- **Delete** deletes it (with confirmation); **Ctrl+Z** restores it.
- **Apply Template…** (**Ctrl+T**, the action bar or right-click menu) lets you choose a saved template and writes its Payee, Category, Payment, Tags and Status to every selected transaction in one batch; tick Overwrite in the template to replace existing values, otherwise only empty fields are filled.
- **Ctrl+Z** undoes the last ledger change, including flag changes, Alt+V, templates, bulk edits, add/edit/delete and CSV imports.
- **Enter** in the search box jumps focus to the filtered results.
- **Tab / Shift+Tab** return to the filters when needed.

### Credit-card accounts

Credit-card accounts track **debt**. LetoBank stores charges as negative expense
amounts internally, like every other account, so reports and net totals stay
correct. The interface shows them the way a card statement does:

- **Accounts panel:** a card with **$160.63 owed** shows **+$160.63**. The
  grand total subtracts card debt, so it is a net figure.
- **Ledger:** the amount columns are **Charge** and **Payment**. Charges are
  positive and red; payments or credits are negative and green. The running
  balance is the amount owed.
- **Transaction editor:** for a card account, **Expense** becomes **Charge** and
  **Income** becomes **Payment**. Enter the amount as it appears on the
  statement; the opposite sign is stored internally.
- **Opening balance:** when creating or editing a card, enter the amount owed
  as a positive number.
- **Imports:** Nubank and Mercado Pago credit-card statements are converted
  automatically. A charge shown as `+$64.33` is stored as an expense and shown
  as `+$64.33` in the card ledger.

This keeps the statement view while reports count charges as expenses and the
grand total subtracts card debt.

### Searching text

Search boxes ignore case, accents, tildes and other diacritics throughout the
app: `cafe` finds `Café`, `nandu` finds `Ñandú`, and `lodz` finds `Łódź`. This
applies to the ledger, reports, category lists, rules and templates,
payee/category completion, and the `Ctrl+K` shortcut filter.

### Searching by amount

The simplest search is a bare number. Entering `283` matches amounts whose
absolute value starts with `283`, regardless of sign or cents:

- `283.00`
- `283.50`
- `2830.00`
- `-2830.05`
- `28300.00`

It also matches the digits `283` in the payee, memo, category, payment, number
or tags, even when the amount is different. A memo such as `Amazon 2,830.05`
matches too.

A decimal narrows the match: `283.5` matches `283.50` but not `2830.00`, and
`2830.05` matches `2830.05` but not `2830.00`. Use a trailing dot to match a
whole-number part exactly: `2830.` matches `2830.05` but not `28300.00`.
The amount filter uses the transaction total, so a split parent matches its
full bank amount.

For explicit conditions, the search box also accepts:

- `amount:100` or `amount:=100` — exactly 100
- `amount:>500` — greater than 500
- `amount:>=500` — 500 or more
- `amount:<0` — all expenses
- `amount:<=250` — 250 or less
- `amount:100..250` — inclusive range

Combine them with text: `coffee amount:<0`. Multiple amount expressions are
combined with AND.

## Split transactions

The transaction editor has a **Split…** row. It opens the split editor, where one bank transaction can be divided across two or more categories.

- Each allocation has its own category, memo, tags and amount.
- Percentage labels show how the bank amount is distributed.
- **Add another split** adds a line; **×** removes one; **Distribute remainder** assigns the unassigned difference to the last line.
- The dialog will not save until there are at least two category allocations and their total matches the transaction amount.
- **Remove split** in the transaction editor returns it to a normal single-category transaction.
- The parent transaction keeps the full bank amount and stays in the account ledger as one parent row with a **Split · N parts** badge. The individual allocations appear beneath it as child rows.
- Balances use the parent amount only. Reports, budgets, category totals, category transaction lists and the spending charts use the split allocations, so nothing is double-counted.
- Selecting a child row acts on its parent transaction. Split parents are edited or deleted one at a time; bulk edit skips them.
- **Ctrl+Z** restores split allocations after an edit or delete.

Scheduled transactions and transfers are not split in this version.

## Payees

**Manage → Payees…** opens the payee manager. It lists every registered payee with its optional notes and the number of posted plus scheduled transactions linked to it.

- **New…** creates a payee with a unique name and optional notes.
- **Edit…** renames the payee and updates every linked transaction and scheduled item immediately.
- Names are unique case-insensitively, so `Cafe` and `cafe` cannot both exist.
- **Delete** on an unused payee asks for confirmation and removes it.
- **Delete** on a payee with linked transactions opens a reassignment dialog. Choose another payee, then **Reassign & delete**; every linked posted and scheduled transaction is moved to the replacement before the old payee is removed.
- If no other payee exists, the manager asks you to create one first instead of leaving orphaned references.
- Double-click a payee to edit it, or select one and press `Delete`.

The registry updates automatically when transactions, schedules, imports, transfers or rules introduce a new payee name.

## Subcategories

**Manage → Categories…** opens a category manager instead of a read-only list.
Expense and income categories are split across **Expense** and **Income** tabs.
Each tab shows a tree of parent categories with their subcategories and a
right-hand **Transactions** column with the number of posted, non-voided
transactions assigned to each: parents show the total including their
subcategories (the tooltip gives the direct count), while children show their
own count. Split transactions count once per transaction, even when their
allocations span several subcategories. Use **Expand all** / **Collapse all**
to change the tree, and the sort menu to order by name, **Manual (drag to
reorder)**, most transactions or fewest transactions. The search box beside the
tabs filters both trees by category name or `Parent : Child` full name; **Ctrl+F**
focuses it. Add, edit and delete categories, and give any
of them subcategories — HomeBank style, two levels deep. Subcategories show
everywhere as **Parent : Child** (the transaction editor's category field, the
ledger, CSV export), inherit their parent's colour unless overridden, and must
share its type.

- **Drag and drop** a category onto another to make it a subcategory, or
  between rows to reorder siblings. Dropping a child between top-level rows
  promotes it back to top level. The manager switches to **Manual** order and
  saves the result; only two levels are allowed, and a category that already
  has subcategories cannot be nested under another.
- **Color…** changes the selected category's tag color. The choice is stored
  with the category color overrides, so the tree swatch, donut/pie/bar charts,
  reports, ledger category chips and budgets all update. The same color appears
  in the Visuals dialog, and choosing the theme color again removes the
  override.
- Categories and their subcategories are listed **alphabetically** (case
  insensitive) by default in the manager, every category picker, the budgets
  window and the reports; choose **Manual** to keep a dragged order.
  Subcategories stay grouped under their parent.
- **New…** adds a category of the active tab's type; picking a parent makes it a
  subcategory. Selecting a row first pre-fills that row as the parent, so adding
  a subcategory is one click. Editing a category moves it to the matching tab if
  its type changes.
- Select a category and press **Enter** (or double-click it) to edit it.
- Categories are also created just by typing them. In the transaction editor,
  type a name that is not in the list and save; type **Parent : Child** (with
  or without spaces around the colon) to create the parent if needed and the
  subcategory in one step. The same text in a CSV import builds the hierarchy
  automatically. Matching is case-insensitive, so existing categories are
  reused rather than duplicated.
- Select one or more categories (Ctrl/Shift-click) and press **Delete** (or use
  the **Delete** button) to remove them together. A warning asks for
  confirmation and states that the deletion cannot be undone; the safe
  **Cancel** button is the default, and pressing **E** activates **Delete** in
  that warning. Selected subcategories are removed before their parents, so
  their transactions follow the parent's reassignment.
- **Transactions…** shows every posted transaction filed under the selected
  category in a modal, newest first, with date, account, payee, category,
  status and amount. A parent also includes its subcategories' transactions by
  default (toggle **Include subcategories**), and the search box filters by
  payee, memo, account or tags. A summary line shows the count and net total,
  excluding voided rows.
- Deleting a subcategory moves its transactions to the parent; deleting a
  parent turns its subcategories into top-level categories and leaves its own
  transactions uncategorized.
- Reports list each **Parent : Child** as its own row in the table view, while
  the pie and bar charts and the dashboard donut fold subcategories into their
  parent's total.
- A budget on a category covers its subcategories' spending too; you can also
  budget a subcategory on its own.
- CSV import accepts `parent : child` category text and creates the hierarchy
  automatically; CSV export writes the same format back out.

## Templates

**Manage → Templates…** opens the template library. A template is a saved set of
values that can be applied directly to any selected ledger transactions — no
condition or search text is involved. Use the search box to filter by template
name or any assigned value; **Ctrl+F** focuses it. **New…** and **Edit…** open the
same Assignments form used by rules. **Duplicate** (or **Ctrl+D**) copies the
selected template with all its values and adds a `(copy)` suffix to the name,
so variations can be created without rebuilding every field.

Create one straight from the ledger: select exactly one transaction and choose
**Create Template from Transaction…** in the right-click menu or **Edit**. The
dialog lists **Payee**, **Category**, **Payment**, **Tags** and **Status** with
the transaction's values. Empty fields are disabled, and any checked field can
be unchecked to leave it out. The template uses the normal fill-empty defaults
with no overwrite flags. Status stores the strongest current flag, in the order
Voided, Reconciled, Cleared, Remind, Flagged; **No status** is treated as
empty.

- **Name** identifies the template.
- **Payee**, **Category**, **Payment**, **Tags** and **Status** hold the values.
- **Payee**, **Category** and **Payment** each have an **Overwrite** box.
  Checked, the existing value is replaced; unchecked, the value only fills a
  field that is still empty.
- **Tags** chooses **Fill empty**, **Append** or **Overwrite**. **Fill empty**
  only writes tags when the transaction has none; **Append** adds any missing
  tags while keeping the existing ones; **Overwrite** replaces the whole tag
  list.
- **Status** can be left unchanged, or set to **No status**, **Cleared**,
  **Reconciled**, **Remind**, **Flagged** or **Voided**. Applying a status
  replaces the transaction's existing status flags.
- **The memo is locked** and omitted from template editors because it identifies
  duplicate transactions. Legacy template memo assignments are cleared on
  database open and are never applied to transactions.

In an account ledger, select one or more transactions and choose **Apply
Template…** from the action bar or right-click menu. Pick a saved template from
the searchable list and press **Apply to N**. You can also create, edit or delete
templates from that dialog. Every selected transaction is updated in one batch,
the selection stays in place, and **Ctrl+Z** undoes the whole application.
Transfer legs, split parents and split child rows are skipped so their linked
data stays consistent.

Templates are stored in the database and are available in every account.

## Automatic assignment rules

**Manage → Rules…** opens a list of assignment rules. Use the search box above the list to filter by rule name, condition text, or any assigned payee, category, payment or tag; **Ctrl+F** focuses the search box. If nothing matches, press **Enter** to create a new rule prefilled with the search text. Rules can also be applied to existing ledger transactions from **Tools → Apply Rules** in an account ledger: choose **To Selected Transactions** or **To All Transactions in Account**. A confirmation shows how many will be checked, transfers and split transactions are skipped, **Ctrl+Z** undoes the batch, and the ledger reports how many transactions were actually modified. Rules run automatically
when a transaction is **added or imported**, filling in fields for transactions
that match their conditions. Existing transactions are not rewritten.

Each rule has two sections:

- **Conditions** — one or more conditions combined with **any condition (OR)**
  or **all conditions (AND)**. Use **Add condition** and **Remove** to build the
  list. Each condition has search text plus checkboxes choosing whether to look
  in the **Memo**, the **Payee**, or both; **Case sensitive** and **Regular
  expression** options; and an optional **amount filter** with `=` exactly,
  `-` at most and `+` at least. The **AND** box requires both the text and the
  amount to match inside that condition; unchecked, matching either one is
  enough. Expenses are negative, so “at most −100” finds expenses of 100 or
  more.
- **Assignments** — **Payee**, **Category**, **Payment** and **Tags**. Each has
  an **Overwrite** box. Checked, the rule replaces the existing value;
  unchecked, it only fills a field that is still empty. Blank assignments are
  skipped, so a rule can set just a category or just tags. **The memo is
  locked**: rules cannot change it because the memo is the primary field used
  to identify duplicate transactions. Existing legacy rule memo assignments
  are cleared when the database opens, while their other assignments remain.

The manager lists each rule's conditions and every field it modifies, wrapped
across lines with the overwrite/fill-empty mode. Selecting a rule shows its
modified field names and assignments in the details box below the list, and
the full summary is also available as a tooltip. The manager lets you
**New…**, **Edit…** and **Delete**, and unticking a rule disables it without
deleting it. Rules run from top to bottom, so a later overwrite rule wins. A
Category typed into the rule that does not exist yet is created when you
save, including `Parent : Child` subcategories.

### Importing HomeBank rules

HomeBank keeps its automatic assignments inside the wallet XML. Open
**Manage → Rules… → Import from HomeBank…** and choose a `.xhb` file. LetoBank
reads the `<asg>` rules together with the wallet's payee and category tables,
so references become names and missing categories are created, including
`Parent : Child` subcategories. HomeBank's memo/payee search field,
case-sensitive and regular-expression options, amount equality, payment modes,
tags and overwrite flags are mapped directly; a rule's **Notes** becomes its
rule label instead of a transaction memo assignment. Prefilled rules, rules
with no usable assignment and exact duplicates are skipped, and the summary
explains why. Transactions already in the database are not changed.

## Reports

![LetoBank reports window](screenshots/reports.png)

**Reports → Reports Window…** (`Ctrl+R` in the main window; in a ledger `Ctrl+R` reconciles the selected rows) opens a live report over the current
database. The toolbar's **Spending report** button also opens this window. The
left **Display** panel controls the report:

- **Mode** — **Total** groups the whole date range; **Time** breaks it down by
  month.
- **View by** — Category, Payee or Account (hidden in Time mode).
- **Type** — Expense or Income. Uncategorised transactions appear in both
  reports, as they do in HomeBank.
- **Sort by amount** — largest first instead of the category order.
- **Filter** — free-text search over payee, memo, tags and category, plus an
  account filter.
- **Date range** — All dates, This month, Last month, This year, Last year or
  a custom From/To pair.

Transfers are excluded from income/expense reports and from the
**(no category)** group: moving money between accounts is not income or
spending. Transfer legs remain visible in both account ledgers and continue to
affect their account balances. Every transfer leg is tagged `transfer`, and
that tag is preserved through edits, bulk changes and undo.

The header always shows the **Expense**, **Income** and **Total** for the
filtered rows. Switch between the three views from the toolbar or with
`Ctrl+1` / `Ctrl+2` / `Ctrl+3` / `Ctrl+4`:

- **Table** — one row per category/subcategory (`Parent : Child`), payee,
  account or month, with amounts and a totals row.
- **Pie chart** — donut with a legend showing the exact amount and share.
  Click a category slice or legend row to open that category's transaction
  list, filtered to the report's date range, account and search. Clicking
  **(no category)** opens the list of uncategorized transactions.
- **Bar chart** — horizontal amount bars in Total mode, or a monthly
  income/spending chart in Time mode. Hover a bar for its details; in Time mode
  a click pins the crosshair/readout and a double-click opens that period.
  Click a category bar for its transaction list; in Payee or Account mode the
  click selects the matching table row.
- **Sankey diagram** — accounts on the left flow into categories, payees or the
  account total on the right; in Time mode the months flow into the period
  total. Small groups are folded into **Other** after the top ten. Hover a node
  for its total.

Every change applies immediately, and open report windows refresh when the
ledger changes or `F5` is pressed.

## Budgets

**Reports → Budgets…** (`Ctrl+B`), or the toolbar's **Budgets** button, opens a
monthly budget window for expense categories. Each category gets a progress bar
comparing this month's spending with its budget, with green, amber and red
states as the month fills up, plus a **Remaining** or **Over by** amount.

The main screen also has a compact **Budgets** panel on the right half of the
bottom strip, beside Scheduled / Future / Remind. It shows the current month's
budgeted, spent and remaining totals with the same per-category rows, has its
own **← / →** month navigation, **This month** and **Set budgets…** actions, and
can be hidden from **View → Budgets Panel**. Categories are ordered by
**percentage used**, highest first, so the budgets closest to their limit stay
at the top; equal percentages are ordered by name.

- **Set budgets…** lists every expense category. Enter a monthly amount and
  save; enter **0** to remove a budget. Budgets repeat every month.
- **Month starts** in the toolbar chooses the day of the month each budget
  period starts counting (1–31). A start day of 15 makes the January budget run
  from 15 January to 14 February; the header shows the exact date span. Short
  months use their last day, so a start day of 31 becomes 28 February.
- **← / →** move to the previous or next month; **This month** jumps back.
  Past months use the transactions recorded in that month, so trends and
  remaining amounts update automatically.
- Each row shows a **six-month spending trend**. Click the mini chart to open a
  larger per-category trend dialog with the exact monthly amounts.
- The header summarises the total **Budgeted**, **Spent** and **Remaining** for
  the selected month. Voided transactions and income categories are excluded.
  A budget on a category also counts its subcategories' spending, and
  subcategories can carry their own budget.

## Utilities

**Tools → Utilities…** opens a desktop module for electricity and water meters.
Meters are stored locally in the same SQLite database as the ledger.

- **Meters** carry a name, optional property, kind (**Electricity** uses `kWh`,
  **Water** uses `m³`), optional account and bill category (for example
  `Utilities : Electricity` or `Utilities : Water`), meter number, billing
  cycle in days, optional unit rate and fixed charge, and a reading
  multiplier.
- **Daily readings** record a date and cumulative meter value. Consumption,
  days since the previous reading and daily rate are calculated automatically;
  entering a reading for an existing date replaces it. Lower readings are
  flagged for checking instead of producing negative consumption.
- **Alerts** are advisory: a water meter increasing on three consecutive short
  intervals suggests a possible leak or continuous flow, electricity above its
  recent rolling median is flagged as excess use, and meters with no recent
  reading get a reminder.
- **Bill estimates** project the next cycle from recent daily usage and show
  estimated units and cost, using the meter's unit rate or deriving the rate
  from the latest linked bill.
- **Bills** link one-to-one to an unlinked, non-voided transaction in the
  meter's category (and account, when configured). Linking is advisory and
  never changes the transaction's amount or category; unlinking leaves the
  transaction untouched. The window shows the period, usage, bill amount, cost
  per unit and linked transaction.
- **LetoMeter companion** — pair the Android OCR app from **Tools → Connect
  LetoMeter (QR)…**. It photographs a meter, runs on-device ML Kit OCR, asks
  you to confirm or edit the number, queues readings offline, and syncs them to
  the same `utility_readings` table. The Utilities window refreshes as readings
  arrive.

## Personal loans

![Loan list](screenshots/prestamos.png)

**Manage → Loans…** opens the module. A loan is an account of type **Loan**
plus a contract. Creating the loan from the module creates the account
automatically with the principal as a negative balance.

### Create the contract

**Manage → Loans… → New loan…** captures:

- institution, first payment date
- loan amount (principal), total to pay and term in payments
- monthly payment (defaults to `total to pay ÷ term`, editable)
- annual rate, rate type (fixed/variable), whether the rate includes VAT
- CAT (captured from the contract, not calculated)
- late annual rate and grace days
- opening commission, base, whether it includes VAT and when it is charged
- partial and full early-payment commissions
- configurable VAT (16% default), payment account and notes

The opening commission is calculated as `base × percentage × (1 + VAT)` when
VAT applies. Example: `37,000 × 1% × 1.16 = 429.20`.

If you have a **Mercado Pago loan contract PDF**, use **Import contract PDF…**
in the Loans window. The app reads the official amortization table and uses the
contract's capital, interest, VAT, payment and due dates exactly; it does not
recalculate them. When the table's capital includes the opening commission,
that commission is treated as financed. Imported official tables are fixed, so
their contract fields and early-payment action are read-only.

### Amortization schedule

![Loan detail](screenshots/prestamos-detalle.png)

**Open…** shows the contract, balance, the estimated schedule for each
installment (opening balance, interest, VAT, principal, payment and ending
balance) and the status of every installment. Interest is
`outstanding balance × annual rate ÷ 12`; VAT applies only to interest and
commissions, never to principal. The last installment absorbs the remaining
balance.

The module always shows:

> **Estimated calculation; the contract prevails.**

The estimate can differ from the contract. In the Excel example, the estimated
cost is `3,345.01` against the contract's `3,213.92`; the form shows the
difference. That is why the payment, interest and VAT can be corrected when
each installment is recorded.

In official contract-table mode, the schedule is not an estimate: the exact
bank rows are used, including the financed opening commission and the actual
due dates. That keeps fixed payments fixed and avoids lowering the last
payment to absorb a rounding difference.

### Payments

![Register payment](screenshots/prestamos-pago.png)

**Register payment** creates the real movement:

- a **transfer** for the total paid from the payment account to the loan
  account
- a **split expense** in the loan account for interest, VAT and late fee

The net reduces the loan principal. The payment account shows a single
outflow for the total, which makes it easy to reconcile with the bank.
Interest, VAT and late fees still appear in reports and budgets.

In the payment dialog you can change the actual date, account, amount,
interest, VAT and late fee. The applied principal and resulting balance are
recalculated before saving.

A transfer created directly to a loan account is also matched automatically:
when the amount covers the scheduled installment and the transfer date is on
or before its due date, the app records the scheduled interest/VAT split,
marks that installment paid and applies any extra to principal. Future-dated
transfers are not matched until their date, and transfers after the due date
are not matched automatically. Every transaction posted to a Loan account is
marked cleared and reconciled automatically.

### Late fees

After the grace days:

`overdue amount × late annual rate × days late ÷ 360`, plus VAT.

Example: `6,702.32 × 46% × 10 ÷ 360 = 85.64`; with 16% VAT the estimated
late fee is `99.34`. The payment dialog proposes it and lets you correct it.

### Early payments

**Early payment…** applies a direct principal payment. The app uses the
contract's partial or full commission, adds VAT on the commission, records the
transfer and recalculates the remaining installments. If the payment pays off
the loan, the full commission applies and the pending installments are
removed.

### Alerts

By default the app shows alerts:

- 7 days before the due date
- 3 days before
- on the due date
- for overdue installments, with the estimated late fee

The alert list appears when **Loans…** is opened, and a toast is shown at
startup when there are pending alerts. **Configure alerts…** changes the days
and enables or disables overdue alerts.

### Corrections and limitations

- After payments are recorded, the original principal, term and first payment
  date are locked; the rate, monthly payment, total and notes can still be
  edited.
- A variable rate is stored, but the schedule is calculated as fixed until you
  update the contract rate.
- The opening commission is included in the estimated cost. If the contract
  charges it separately or deducts it from the amount, use **Post opening
  commission** in the detail to record it as an expense; if it is financed,
  include it in the principal or the total to pay.
- Official bank amortization tables are not imported and CAT is not calculated;
  CAT is captured exactly as it appears in the contract.

## What the welcome page includes

- **Account tree** — Bank, Cash, Credit card, Loan and Savings groups with collapsible rows, alert markers for accounts with unreconciled transactions, and the four reference columns: **Reconciled, Cleared, Today, Future**. **Preferences → Columns** chooses which of those balance columns are shown; **Reconciled** is always kept. Group totals and the grand total update from the ledger. Account names stay readable when the sidebar narrows: unwanted or overflowing balance columns drop away, least important first, instead of truncating the names. The list opens focused: **↑/↓** walk the accounts, **Home/End** jump, and **Enter** opens the selected account's ledger.
- **Spending donut** — top ten expense categories plus *Other*, drawn with `QPainter`. Switch the footer to **Income** for the top ten income categories, change periods from the same footer, and pick **Donut**, **Pie** or **Bars** as the chart style (remembered). The category legend sits below the chart in up to two columns; hovering a slice or legend row shows that category's name, amount and share in the donut hole. **Click a legend row to isolate that category** (its slice stays bright and the rest dim; click again to restore), or **double-click** it to open the category's transaction list. Clicking a slice or bar opens the transaction list directly.
- **Spending & Revenue bars** — twelve months of income above zero and spending below, with the exact plotting style of the reference (green up, red down, 100k grid, year tag). Hover a month for a crosshair and readout with income, spending and net; **click to pin** the readout, click again to unpin, and **double-click** a month to open it in the Reports window. When the charts row gets too narrow, Spending & Revenue hides so Top Spending stays readable, and returns when the window widens.
- **Scheduled strip** — Scheduled lists upcoming bills; Future and Remind are filtered views of the ledger (posted future-dated transactions and reminder-flagged transactions), just like HomeBank. **Remind** is the default tab; **Preferences → Tabs** sets the first/second/third order, and the first tab is the one shown. Scheduled rows have working **Skip**, **Edit & Post** and **Post** actions; ledger rows open the account ledger. Right-click the strip header or use **View → Scheduled Columns…** to show or hide columns; the choice is remembered. The empty HomeBank-style Late / Still / Flag / Pay./Num. columns start hidden. The bottom area is split horizontally, with a compact **Budgets** panel on the right.
- **Visuals** — the toolbar palette button opens a live-preview dialog for the font family, **body/heading/emphasis** weights (the active Expense/Income/Transfer tab uses **emphasis**), panel frame colors (theme, one color for all, or per panel), and per-category colors. The category list can be sorted by amount, usage count or name; changes apply immediately and are remembered. See **Theme** below for saving the whole look as a named preset.
- **Reference chrome** — the File/Edit/View/Manage/Transactions/Reports/Tools/Help menu, icon shortcut toolbar, account footer tools, filter flyout, and the “Your accounts” status row.
- **Window-name badges** — every main window and dialog shows its internal class name in a small top-right badge: **MainWindow**, **LedgerWindow · Checking**, **ReportsWindow**, **BudgetWindow**, **CategoriesDialog**, **TemplateDialog**, and so on. Click a badge to copy that name; it is not stored in the database.

The demo figures are aligned to the reference: last 30 days **$167,248.99**, reconciled **$20,289.30**, today/future **−$97,263.62**.

## Features beyond the screenshot

- **Account ledger** — a HomeBank-style transaction window per account, with date/last-import/type/status filters (including a custom date range, a **Last import** view and **No tags**), a search box, running balance, reconciliation/remind/flag/void icons, account balance summary, add/edit/inherit/delete actions, and transaction copy/paste.
- **Matching highlight** — `Alt+H` toggles a read-only highlight for one selected ledger row without changing data. It starts on in **Exact amount (one-to-one)** mode; **Tools** switches between exact-amount pairs and subset sums from the 7 days before and remembers the last mode. **Exact match options…** customizes the ± day window, voided inclusion, sign matching and memo/payee/category/payment/tags/number criteria. When matches are reported, **Show matches** filters the ledger to those rows and **Clear filter** restores it.
- **Probable duplicates** — **Tools → Probable duplicates…** groups transactions with the same absolute amount, a matching memo prefix and dates within ±7 days. Select a whole group or individual rows to edit, void/unvoid, mark cleared, mark reconciled, or select them in the ledger; the list refreshes after each action.
- **Same-day ledger ordering** — `Ctrl+Up` / `Ctrl+Down` (or **Edit → Move Transaction Up/Down**) moves selected transactions within their day, persists the order, and stops at day boundaries.
- **Linked refunds** — select a purchase and its positive refund(s) and use **Edit → Link Refund to Purchase…** (or right-click). Selecting refund(s) alone opens an auto-ranked candidate list scored by opposite sign, amount closeness, memo/payee match, account and date proximity. One purchase can have multiple partial refunds up to the original charge. The ledger shows **REFUND** on refund rows and **REFUNDED** on purchases, **Open Linked Transaction** jumps to the counterpart (across accounts too), and **Unlink Refund** removes links. Linked refunds net against the original expense category in expense reports, Sankey, monthly reports, category slices, cashflow and budgets instead of appearing as income. Deleting or voiding one side unlinks the group; linking, unlinking and deleting remain undoable with Ctrl+Z.
- **Ledger clipboard** — `Ctrl+C` / `Ctrl+Shift+V` duplicate transactions within or across accounts; `Ctrl+V` toggles void and `Ctrl+B` toggles remind on selected transactions, `Ctrl+Shift+C` copies memo text, `Ctrl+Shift+A` copies comma-formatted amounts and `Ctrl+Shift+S` copies the selected transaction database ID number(s).
- **Ledger action history** — click the contextual hint on the right of a ledger's action bar to open the last 100 actions performed in that window, newest first, with timestamps. The list is session-only and cleared when the ledger closes.
- **Shortcut feedback** — activating a ledger action or shortcut shows a centered toast naming the action; it holds for two seconds, then fades and shrinks into the bottom-right corner without blocking input or changing ledger data. The main window uses the same toast for its messages.
- **Transaction editor** — Expense/Income/Transfer tabs, payment mode, number, tags, status icons, type-to-search combos, automatic payee-based category suggestions that never overwrite chosen/loaded categories, split allocations, and Enter-to-save.
- **Transaction edit sound** — a short local cue after successful transaction add/edit/delete, status or flag changes, transfers, undo, rule/template batches, imports and phone sync, with no sound for failed/no-op actions. **Preferences → Edit sound** lets you disable it, pick Chime / Click / Bell / Soft, choose a custom WAV/MP3/OGG/FLAC file, set volume 0–100% and preview with **Test**.
- **Hidden scrollbars** — every vertical and horizontal scrollbar across LetoBank is zero-size and transparent, including tables, lists, trees, combo popups, text views and scroll areas. Mouse wheel, touchpad scrolling and keyboard navigation continue to scroll all views, and content uses the full viewport width.
- **Wheel-safe input controls** — when a QComboBox (including editable SearchCombo), QSpinBox/QDoubleSpinBox or QDateEdit/QDateTimeEdit/QTimeEdit is closed, wheel events no longer change its value or emit selection/text signals; the wheel is forwarded to the enclosing scroll area instead. Focus is StrongFocus rather than WheelFocus, keyboard interaction and editable type-to-search are unchanged, and an open combo or calendar popup still scrolls normally.
- **Btop-style titled dashboard panels** — the Accounts, Top 10 Spending, Spending & Revenue, Scheduled and Budgets panels sit in rounded frame outlines with their titles embedded in a real transparent gap in the top border. Frame colors apply to both the line and title, follow per-panel Visuals colors and live theme changes, terminal themes keep their 4 px radius, and a 22 px top inset keeps headers, controls, charts and readouts clear at default and minimum window sizes.
- **Preferences sections** — thin horizontal dividers use a theme `DIVIDER` token defaulting to `#4BCCD8` between the Preferences dialog sections: header, Appearance/themes, display filters, edit sound, tabs, account columns, ledger windows, file chooser, config backup and database actions. The Preferences content lives in a scroll area, so it scrolls with the mouse wheel, touchpad and Page Up/Down while keeping the globally hidden scrollbar style.
- **Activity history** — a Markdown action log beside the database with **View Activity History** and **Save Activity History As…** in the File menu, flushed every five minutes.
- **Startup database chooser** — before the main window opens, shows the full database path with **Start** and **Change…**. A missing or temporary path disables Start, and temporary databases are never remembered. **Change…** uses the file chooser selected in **Preferences → File chooser**.
- **Single instance** — an OS file lock (fail-closed) plus a per-user local socket prevents a second LetoBank process from running. A relaunch is rejected immediately, even before the startup database chooser, and asks the running copy to come forward; an explicit `--db` path is forwarded to switch that window's database.
- **File chooser** — a built-in **LetoBank chooser** with a superfile-style sidebar, browser, preview and metadata panels, keyboard navigation, search and filters. **Preferences → File chooser** can switch to the **Qt file dialog** or the **System portal**. It is used for database open/save, imports, exports, chart images, setup backups and activity history. **Ctrl+B** pins the current folder under **Bookmarks** at the top of the sidebar (the first bookmark is focused when the chooser opens); **Alt+S** focuses the places sidebar from the keyboard.
- **Import menu** — `Ctrl+I` opens a source picker for CSV, Airbnb, Booking, Banamex, Nubank and Mercado Pago imports; each main-window import writes a full pre-import backup and can be reverted from the same menu.
- **Knowledge base** — press `?` or use **Help → Knowledge Base (?)** to open a searchable, accent-insensitive browser of the bundled documentation, with live results, snippets, rendered article content and keyboard navigation. It works from any window and ignores `?` typed inside text fields.
- **CSV import** — automatic English/Spanish header detection, required Date/Amount/Memo mapping with only those necessary fields visible by default and optional mappings behind a Show optional fields toggle, remembered header profiles, mapped-row preview with sortable columns and per-row import checkboxes, multi-row selection with Space/Uncheck selected, optional automatic assignment rules, occurrence-aware duplicate detection by memo with an optional per-account date window, automatic 0.05-or-less same-memo matching, same-date 0.90-tolerance matching and repeated valid rows kept by default, a highlighted target-account banner with a large selector, optional memo-to-payee fallback and session-only **NEW** badges on imported ledger rows.
- **Import source column** — every imported row records a dedicated, searchable **Source** value such as `CSV`, `Airbnb`, `Booking` or `Mercado Pago`, separate from its tags. Existing `src…` tags are migrated automatically.
- **Statement matching** — **Account → Match Document** reuses the CSV, Airbnb, Booking, Banamex, Nubank and Mercado Pago parsers, previews one-to-one document ↔ ledger matches over a chosen date range, and marks selected matches cleared/reconciled only after confirmation. It never creates or deletes transactions.
- **Airbnb import** — groups transactions by confirmation code, splits reservations into reservation, cleaning-fee and service-fee rows, reconciles each group to the source `Monto`, and includes the guest name in each memo.
- **Booking import** — merges Booking payout and Sabee reservation exports, unpivots the amount columns and adds room names before the standard import preview.
- **Banamex import** — converts saved Banamex HTML statements (dates, memos and amounts) before the standard import preview, marking rows as **En proceso** when they contain the text or the orange status circle, and importing them as **Remind**.
- **Nubank import** — converts Nubank México credit-card PDF statements into the standard import preview, keeping statement signs in the preview and storing them with liability signs so reports count charges as expenses; it preserves virtual-card and SPEI-abono notes in the memo and warns when the parsed rows do not match the statement's charge/payment totals.
- **Mercado Pago import** — accepts text-based credit-card PDF statements, the raw Mercado Pago CSV export, or saved Mercado Pago **Actividad** HTML pages (embedded activity JSON, local dates, title/memo mapping, rejected rows voided and no sign inversion). PDFs preserve installment labels, skip the opening balance and keep statement signs in the preview (stored with liability signs for credit-card accounts). The CSV export writes an amount row plus a separate fee row when `FEE_AMOUNT` is nonzero, labels payouts **Retiro**, joins `SOURCE_ID - SALE_DETAIL - POI_ID - EXTERNAL_REFERENCE` in the memo (fee rows add **Comisión**), tags **Antillas** / **Six Contoy**, sets payment to **MercadoPago**, and reports a settlement-total mismatch in the import note.
- **Reports window** — HomeBank-style Display panel, Category/Payee/Account and monthly grouping, Expense/Income types, date presets and custom ranges, search and account filters, and table, pie, bar and Sankey views. Transfers are excluded from the income/expense totals. Category pie slices, legend rows and bars open that category's transaction list using the report's date range, account and search; **(no category)** opens the uncategorized list; non-category charts select the matching table row. Listed transactions can be edited in place and the report refreshes after saving. Hovering a category row highlights the matching dashboard donut slice, and hovering the dashboard donut highlights the report row (both windows can stay open); inside the pie view, hovering a slice highlights its legend row and vice versa.
- **Budgets window** — monthly per-category expense budgets with progress bars, remaining/over amounts, month navigation, a configurable day-of-month period start and six-month trend charts that zoom into a larger dialog; the dashboard embeds a compact version beside the scheduled strip.
- **Utilities** — electricity and water meters with daily cumulative readings, consumption/day rates, leak and excess-use alerts, billing-cycle cost estimates from a configured or bill-derived rate, and advisory one-to-one links to utility-categorized transactions.
- **Personal loans** — Loan account type, contract capture (principal, total to pay, term, rates, CAT, opening commission, late fees and early-payment commissions), estimated amortization schedule, transfer payments with automatic installment matching, automatic loan-account reconciliation, early payments and configurable alerts.
- **Payee manager** — registered payees with posted/scheduled counts, unique names, optional notes, safe rename propagation and reassignment-before-delete for linked transactions.
- **Automatic assignment rules** — a rules manager with multiple conditions combined with ANY/ALL (memo/payee search, case-sensitive and regex matching, optional amount filters with AND/OR) and one shared Assignments set (payee, category, payment and tags, each with overwrite-or-fill-empty behavior; the memo is locked because it identifies duplicates), a wrapped manager summary plus a selected-rule fields box, and rules that run on newly added and imported transactions.
- **Subcategories** — a category manager with separate Expense/Income tabs, a parent/child tree, per-category transaction counts, expand/collapse and name/count/**manual** sorting, drag-and-drop to reparent or reorder categories, a **Color…** action for the selected category's tag color, add/edit/delete, per-category transaction lists with search, click-to-sort columns, inline transaction editing, subcategory roll-up and an **Include voided** toggle (voided rows are hidden by default), two-level `Parent : Child` categories everywhere (editor, ledger, CSV import/export), and roll-ups in the donut, report charts and budgets.
- Schedule one-off bills; post or skip them from the home strip.
- Mark posted transactions as cleared, reconciled, remind, flagged or voided; these drive the home balance columns and Future/Remind lists. Voided transactions are kept for the audit trail but ignored by balances and reports.
- SQLite persistence (no server, no account, no telemetry).
- CSV import/export, chart PNG export, demo-data reset, keyboard shortcuts.
- Responsive chart legends and axis labels down to a 1400×760 window.
- **Windows build** — a PyInstaller one-folder bundle built by GitHub Actions, with JetBrains Mono and Font Awesome bundled, `%APPDATA%` config and `%LOCALAPPDATA%` database paths; tagged releases attach `LetoBank-windows.zip`.

## Run it

Requires **Python 3.10+**, **PySide6 6.6+**, **pypdf 4+** (for Mercado Pago PDF statements) and **segno 1.6+** (for the phone pairing QR code).

```bash
cd contapy
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run.sh
```

On Arch, `sudo pacman -S pyside6` is usually enough (no venv needed).

```bash
python3 main.py                 # normal launch
python3 main.py --db my.db      # use a specific database
CONTAPY_DB=/tmp/demo.db python3 main.py
```

The first launch seeds a demo dataset. Data lives at `~/.local/share/contapy/contapy.db` (honouring `XDG_DATA_HOME`) on Linux, and `%LOCALAPPDATA%\contapy\contapy.db` on Windows. Use **Preferences → Reset demo data** to return to the seeded state.

### Install into the app launcher (Linux / Omarchy)

From the repository root:

```bash
./install.sh
```

It creates the virtual environment, installs `requirements.txt`, renders the
application icon, installs a `letobank` command in `~/.local/bin`, and adds a
**LetoBank** entry to your application launcher with
`StartupWMClass=letobank`. Everything stays under your home directory; no sudo
is needed.

To remove the launcher entry, icon and command while keeping the app, virtual
environment, database and config:

```bash
./uninstall.sh
```

For a full removal too, run:

```bash
./uninstall.sh --purge
```

It asks before deleting `~/.local/share/contapy` (database, activity log and
backups) and `~/.config/contapy` (settings and saved themes). The repository
folder itself is left for you to delete.

### Updating

If you installed with `install.sh`, update with one command:

```bash
letobank-update
```

or from the repository:

```bash
./update.sh
```

It fetches `origin/main`, fast-forwards only, refreshes dependencies, the icon
and the launcher entry, and reports the version change. Your database, settings
and saved themes live outside the checkout and are untouched.

To check without changing anything:

```bash
letobank-update --check
```

The update refuses to run if tracked files have local changes; commit or stash
them first. Restart LetoBank after updating.

On Windows, download the latest `LetoBank-windows.zip` and replace the app
folder. Your data stays in `%LOCALAPPDATA%\contapy` and `%APPDATA%\contapy`.

### Windows

The **Windows build** GitHub Actions workflow publishes a ready-to-run
`LetoBank-windows.zip` artifact, and attaches it to tagged releases. Unzip it
and launch `LetoBank.exe`; no Python install is needed.

To run from source instead:

```bat
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
run.bat
```

or run `python main.py` directly. To build the executable locally:

```bat
build_windows.bat
```

The bundle is written to `dist\LetoBank\LetoBank.exe`.

To uninstall, close LetoBank and double-click **`Uninstall LetoBank.bat`** in
the app folder. It asks whether to also delete your database and settings, then
removes the folder. There is no Windows installer or registry entry.

### File chooser

Every file open/save dialog uses the chooser selected in **Preferences → File
chooser**. The default is the built-in **LetoBank chooser**, a superfile-style
terminal file manager:

- A sidebar with pinned **Bookmarks** first, then Quick Access (Home, Desktop,
  Downloads, Documents, Pictures, Videos, Music, Templates) and mounted disks.
  When bookmarks exist, opening the chooser highlights and focuses the first
  bookmark so keyboard navigation can start there immediately.
- A browser panel with filters, search, and size and modified columns.
- A preview panel for images, text, CSV and the first page of PDFs.
- A metadata panel with the selected file's name, type, size, creation date,
  modified date and path.
- Multi-select with Space when an import accepts several files.
- A sort menu for **Name**, **Size**, **Modified**, **Created** and **Type**,
  with an arrow for ascending or descending.
- Each chooser remembers its own last folder and sort order. Mercado Pago
  returns to the last Mercado Pago folder, Airbnb to the Airbnb folder, Banamex
  to the Banamex folder, and so on.

Keyboard:

| Key | Action |
| --- | --- |
| `↑` / `↓` or `j` / `k` | Move the selection |
| `Enter` / `→` / `l` | Open a folder, or choose the file |
| `←` / `Backspace` / `h` | Go to the parent folder |
| `Space` | Select or deselect a file in multi-select mode |
| `Ctrl+A` | Select every visible file in multi-select mode |
| `/` or `Ctrl+F` | Search the current folder |
| `Ctrl+L` | Edit the path |
| `Ctrl+H` | Show or hide hidden files |
| `Ctrl+B` | Add or remove the current folder from **Bookmarks** |
| `Alt+S` | Move keyboard focus to the places/bookmarks sidebar |
| `Ctrl+Shift+N` | Create a folder in the current folder |
| `F5` | Refresh the folder |
| `Esc` | Clear the search or path, then cancel |

Double-click a folder to enter it, double-click a file to choose it, or click a
sidebar shortcut. **Alt+S** moves keyboard focus to the sidebar so a folder or bookmark can be chosen without the mouse. **Ctrl+B** pins or unpins the current folder under
**Bookmarks**. **New folder** or `Ctrl+Shift+N` creates a folder; in the
folder chooser it becomes the current folder, ready to be chosen. In save mode
a file name field appears, and the chooser asks before replacing an existing
file.

The **Qt file dialog** and **System portal** remain available in Preferences.
On Omarchy the system portal is **Folio**. If you use it and the chooser opens
on a hidden special workspace (for example the Quake console), add this to
`~/.config/hypr/hyprland.lua`:

```lua
-- Keep the chooser on the regular workspace.
o.window("folio-chooser", { workspace = "e+0" })

-- Close a special workspace while the chooser is up, then restore it.
local chooser_special = nil

hl.on("window.open", function(w)
  if w == nil or w.class ~= "folio-chooser" then return end
  local special = hl.get_active_special_workspace()
  if special == nil then return end
  local name = special.name:gsub("^special:", "")
  chooser_special = name
  hl.dispatch(hl.dsp.workspace.toggle_special(name))
end)

hl.on("window.destroy", function(w)
  if w == nil or w.class ~= "folio-chooser" then return end
  if chooser_special == nil then return end
  local name = chooser_special
  chooser_special = nil
  hl.dispatch(hl.dsp.workspace.toggle_special(name))
end)
```

Then reload Hyprland:

```bash
hyprctl reload
hyprctl configerrors
```

`e+0` means the open regular workspace. The event handlers hide an open special
workspace only while the chooser is visible, so the chooser is not left behind
the Quake console or scratchpad overlay.

### Switching databases

On a normal launch, LetoBank first shows a small **Database** window with the
full path of the database it is about to open:

- **Start** opens the last used database.
- **Change…** lets you pick a different SQLite database.

The **Change…** picker uses the chooser selected in **Preferences → File
chooser** — the built-in **LetoBank chooser** by default.

The chosen path is remembered in `~/.config/contapy/config.json` (honouring
`XDG_CONFIG_HOME`, or `%APPDATA%\contapy\config.json` on Windows) and is used
on the next launch. The window title also shows the database filename, so it
is always clear which file is active.

If the last database is missing, or if it is inside a temporary folder such as
`/tmp`, **Start** is disabled and the window explains why. Temporary databases
are never remembered, because they can disappear when the computer restarts.
Use **Change…** to select a permanent database.

**File → Open Database…** (`Ctrl+O`) opens another SQLite database without
restarting.

Startup precedence is: `--db`, then `CONTAPY_DB` / `BUDGET_DB`, then the
database remembered from the File menu (only if the file still exists), then
the default location. `--db` and environment overrides skip the chooser and are
one-off; they do not change what is remembered. To go back to the default
database, open it from the File menu or delete `~/.config/contapy/config.json`.

LetoBank keeps one copy running per user. Launching it again — from the
launcher, a desktop shortcut or the command line — brings the existing window
(or an open dialog) to the front instead of opening a second process. If the
new launch names a different database with `--db`, the running window switches
to it.

**File → Save Database As…** (`Ctrl+Alt+S`) writes a consistent snapshot to a
new location and continues working from that copy, so later edits go to the
new file. The new path is remembered for the next launch, and the original
database is left untouched as a safety copy.

### Activity history

LetoBank writes a Markdown record of user actions beside the active database:

```
~/.local/share/contapy/activity-history.md
```

- **File → View Activity History** opens the file in the system Markdown viewer.
- **File → Save Activity History As…** (`Ctrl+Shift+S`) writes a copy to the location you choose.
- Entries are timestamped and append across sessions.
- Buffered actions are written every five minutes while the app is open, and immediately when the history is viewed, saved or the window closes.
- Transaction entries include the payee, amount and memo when one is present.
- The history covers transactions, transfers, scheduled items, imports, exports, account changes, category and rule edits, budget changes, reconciliation/void/undo actions, theme changes and database switching.

Because Ctrl+Shift+S now saves the activity history, **Save Database As…** uses `Ctrl+Alt+S`.

### Daily backups

LetoBank keeps one automatic copy per day in a folder named `dailylbaka` beside
the active database:

```
~/.local/share/contapy/dailylbaka/contapy-2026-11-06.db
```

The backup is created the first time LetoBank runs on a new day, checked again
hourly while the app stays open, and when the app closes. Existing daily files
are never overwritten, so the folder grows by one database per day. Backups are
ordinary SQLite files: to restore one, use **File → Open Database…** to open the
dated file, then **File → Save Database As…** to write it back over your normal
database. Backups follow the database: after **Save Database As…**, the new
location gets its own `dailylbaka` folder.

> **Upgrading from Budget:** if the old `~/.local/share/budget/budget.db` exists, the first LetoBank launch copies it to the new location automatically. The original file is left untouched. `CONTAPY_DB` overrides the path; the older `BUDGET_DB` variable is still honoured.

### Config backups

The database has its own daily copies, and `config.json` can have them too.
Choose a folder in **Preferences → Config backup → Choose…**. LetoBank writes
one copy per day there:

```
config-2026-12-10.json
```

The copy is made when LetoBank starts, checked again hourly, and written when
the app closes. Existing daily files are not overwritten; **Back up now** writes
today's file again so it includes the latest settings. The folder setting lives
in `config.json`, so the backup also keeps the chooser folders, sort choices,
theme, preferences and LAN sync token.

If no folder is configured, LetoBank shows a reminder every time you close it
until you choose one. The reminder offers **Choose folder…** or **Close without
backup**.

### Backing up and moving to another computer

The database holds the accounts and transactions. To reproduce the same *setup*
elsewhere, also copy the **config file** — it is where the appearance and
preferences live.

| What | Linux | Windows |
|---|---|---|
| Database | `~/.local/share/contapy/contapy.db` | `%LOCALAPPDATA%\contapy\contapy.db` |
| Config | `~/.config/contapy/config.json` | `%APPDATA%\contapy\config.json` |

The config contains the theme and saved theme presets, font family and
body/heading/emphasis weights, panel frame colors, category colors, chart
style, scheduled tab order, visible account columns, tiled/floating ledger
windows, date format, ledger status filter, the remembered database path, and
the LAN sync token/port.

Close LetoBank before copying the config. On the new machine, install the same
release, close it once, restore the files to the same paths, and launch. If the
database lives somewhere else, open it once with **File → Open Database…** so
the remembered path is updated.

Also copy when relevant:

- **Custom Omarchy theme** — if the selected theme is not a built-in one, copy
  the theme directory (for example `~/.config/omarchy/themes/<slug>/colors.toml`)
  or the Omarchy current-theme file.
- **Custom font** — a font chosen in Visuals that is not the bundled JetBrains
  Mono must be installed on the new machine, otherwise Qt falls back.
- **`activity-history.md`** — beside the database, if you want the action log.
- **`dailylbaka/` and `import-backups/`** — beside the database, if you want the
  historical safety copies.
- **Phone pairing** — the token and port are in the config; the Android app may
  still need to re-pair if the new machine has a different IP.

Not needed: screenshots, the application code, bundled fonts/assets, or window
size and splitter positions (those are not persisted).

**Preferences → Back up setup…** creates this archive for you: a consistent
database snapshot, `config.json`, `activity-history.md` when present, and a
restore note. Use it before moving to another computer. The config includes the
LAN sync token, so keep the zip private.

Linux:

```bash
tar czf letobank-setup.tgz \
  ~/.config/contapy/config.json \
  ~/.local/share/contapy/contapy.db
```

Windows PowerShell:

```powershell
Compress-Archive `
  "$env:APPDATA\contapy\config.json", `
  "$env:LOCALAPPDATA\contapy\contapy.db" `
  letobank-setup.zip
```

### Theme

LetoBank defaults to **LetoBank CLI** on this branch: a terminal-style theme shared
with LetoBank GO, using near-black panels, cyan/green/red accents, monospace type
and square borders inspired by btop++, cliamp and superfile. It prefers **JetBrains
Mono** and falls back to the Nerd Font variant when the plain family is not
installed. Open **Preferences**
(`Ctrl+,`) and use the **Theme** selector to switch to any theme installed under
`~/.config/omarchy/themes`, `~/.local/share/omarchy/themes` or
`/usr/share/omarchy/themes`. The choice is remembered in
`~/.config/contapy/config.json` and the window is rebuilt immediately with the
new palette — panels, menus, inputs, selection, status colours and the category
donut all follow it. Both dark and light themes work.

The selector also offers **One Dark**, **Omarchy current theme**, which follows
`~/.local/state/omarchy/current/theme/colors.toml` (honouring
`XDG_STATE_HOME`), and **Graphite (built-in)**, the original LetoBank palette.
If the selected theme disappears, LetoBank falls back to the graphite palette;
One Dark and LetoBank CLI are bundled so those choices work without Omarchy
installed.

**Saved themes** captures more than the palette. Use **Save current…** to name
the current look — base palette, font family, body/heading/emphasis weights,
panel frame colors, category colors and chart style — then **Apply** to restore
it later and **Delete** to remove it. Snapshots live in `config.json` under
`custom_themes`; the normal settings are updated when a saved theme is applied,
so the rest of the app (Visuals, chart options, category colors) stays in sync.

Environment variables override the saved choice:

```bash
CONTAPY_THEME=builtin python3 main.py                    # ignore the saved theme
CONTAPY_THEME=letobank-cli python3 main.py               # force the CLI theme
CONTAPY_THEME=one-dark python3 main.py                   # force a theme slug
CONTAPY_THEME_FILE=/path/to/colors.toml python3 main.py  # force a palette
```

### Date format and ledger status

**Preferences** also controls how dates are displayed and which transactions the
ledger shows by default.

- **Date format** offers eight styles and defaults to `yyyy/mmm/dd`, rendered
  like `2026/feb/14`. The choice applies immediately to the dashboard, ledgers,
  scheduled dates, reports, import previews and date pickers. Dates remain
  stored and compared as ISO strings, so the setting only changes presentation.
- **Ledger status** chooses the filter applied whenever an account ledger opens:
  **Any status**, **Unreconciled**, **Cleared**, **Reconciled**, **Remind**,
  **Flagged**, **Voided** or **No tags**. The default is **Any status**.

Both choices are remembered in `~/.config/contapy/config.json` alongside the
theme.

### Transaction edit sound

**Preferences → Edit sound** controls the feedback played after any successful
transaction mutation:

- Tick or untick **Play a sound when transactions are edited** to enable or
  disable it.
- Choose a built-in tone — **Chime**, **Click**, **Bell** or **Soft** — or
  **Custom sound file…** and pick a WAV, MP3, OGG, FLAC, M4A, AAC or Opus file.
  Built-in tones are synthesized locally; custom files play through Qt
  Multimedia.
- Set **Volume** from 0% to 100%; **Test** previews the current controls.
- The choice, custom path and volume are saved in `config.json` when you close
  Preferences.

The sound fires for adds, edits, deletes, clears/reconciles/remind/flag/void,
transfers, splits, undo, bulk edits, templates, rules, CSV imports, phone sync
and loan transaction updates. Invalid or no-op operations stay silent, and
rapid internal steps of one edit are coalesced into a single cue. Headless
sessions (including automated tests) suppress playback.

Toolbar and status icons come from the bundled Font Awesome Free 6.6 Solid web
font, with the original painted shapes as fallbacks. The font is licensed under
the SIL OFL 1.1; see `contapy/assets/FONT-AWESOME-LICENSE.txt`.

### Screenshot mode

The welcome image above was rendered without a compositor:

```bash
python3 main.py --screenshot screenshots/welcome.png --size 1850x835
```

## Using it

| Action | How |
|---|---|
| New transaction | `Ctrl+N`, the **Add** button, or the toolbar page icon |
| Save the transaction window | `Enter` from any field |
| New account | `Ctrl+Shift+N` or **Manage → New Account…** |
| Open the account ledger | Double-click an account, press `Ctrl+L`, or right-click → **Open ledger** |
| Navigate accounts | `↑` / `↓`; **Home/End** for first/last |
| Open an account's ledger | `Enter` on the selected account |
| Edit an account | The pencil in the sidebar footer, or right-click → **Edit account…** |
| New scheduled bill | **Transactions → New Scheduled Transaction…** |
| Post / skip a bill | Select it in the Scheduled tab, then use the bottom buttons |
| Edit a ledger row | Select it in the strip and click **Open Ledger**, or double-click it |
| Edit selected ledger transaction(s) | `Enter` or `E` in the ledger table |
| Reconcile selected ledger rows | `Ctrl+R`, the reconcile icon in the bottom bar, or **Tools → Mark Reconciled** |
| Reconcile the transaction being edited | `Ctrl+R` in the transaction editor |
| Copy selected ledger transactions | `Ctrl+C` |
| Paste copied transactions into the current account | `Ctrl+Shift+V` |
| Toggle void on selected transactions | `Ctrl+V` |
| Toggle remind on selected transactions | `Ctrl+B` |
| Copy selected memo text | `Ctrl+Shift+C` |
| Copy selected amount(s) with thousands separators | `Ctrl+Shift+A` |
| Split a transaction | **Split…** in the transaction editor |
| Remind / flag / void | Select rows in the ledger, then use the icons in the bottom bar |
| Create or edit templates | **Manage → Templates…**, then **New…** or **Edit…** |
| Duplicate a template | Select it in **Manage → Templates…** and press **Duplicate** or `Ctrl+D` |
| Search templates | Type in the search box; `Ctrl+F` focuses it. Use **↑/↓** to move the highlighted result and **Enter** to apply it in the picker |
| Apply a template to several transactions | Select rows, then press `Ctrl+T` or choose **Apply Template…** |
| Change Payee, Category, Payment or Tags without conditions | Store the values in a template and apply it; tick **Overwrite** to replace existing values |
| Protect duplicate detection | Rules and templates never change the memo field |
| Void the exact-amount match and reconcile the selection | `Alt+V` with two or more ledger rows selected; when the only match is already voided the action becomes **Reconcile Selected** |
| Highlight matches for one selected row | `Alt+H` toggles the read-only highlight (on by default); **Tools** chooses exact-amount pairs within ±35 days or subsets from the 7 days before, and remembers the last mode |
| List probable duplicates | **Tools → Probable duplicates…** groups same-absolute-amount rows with matching memo prefixes within ±7 days |
| Undo the last ledger change | `Ctrl+Z`; the **Edit** menu shows the action that will be reverted |
| Open budgets | `Ctrl+B`, the toolbar **Budgets** button, or **Reports → Budgets…** |
| Show or hide the dashboard budgets panel | **View → Budgets Panel** |
| Set or clear a monthly budget | **Set budgets…** in the budgets window; enter `0` to remove one |
| Browse budget months | `←` / `→` in the budgets window, or **This month** |
| Change when a budget period starts | Choose a day in **Month starts** on the budgets toolbar |
| Add a category or subcategory | **Manage → Categories… → New…**, then pick a parent for a subcategory |
| Create a category while editing a transaction | Type a new name in the **Category** field and save; type `Parent : Child` to add a subcategory |
| Rename, retype or move a category | Double-click it in **Manage → Categories…** |
| Delete categories | Select one or more in **Manage → Categories…** and press `Delete`, then confirm the irreversible warning |
| Confirm category deletion | Press `E` in the delete confirmation dialog |
| Search categories | Type in the search box beside the tabs; `Ctrl+F` focuses it |
| Search transactions by amount | Type `283` to match `283.50`, `2830.05`, `28300.00` and memo text; add decimals to narrow, or use `amount:>100`, `amount:<0`, `amount:100..250` |
| Sort categories | Choose **Alphabetical**, **Most transactions** or **Fewest transactions** in **Manage → Categories…** |
| Expand or collapse categories | Use **Expand all** / **Collapse all** in **Manage → Categories…** |
| Show a category's transactions | Select it in **Manage → Categories…** and press **Transactions…** |
| Create or edit assignment rules | **Manage → Rules…**, then **New…** or **Edit…** |
| Search assignment rules | Type in the search box above the list; `Ctrl+F` focuses it. Press **Enter** with no matches to create a new rule |
| Apply rules to ledger transactions | **Tools → Apply Rules** in an account ledger; choose selected or all |
| Import HomeBank automatic assignments | **Manage → Rules… → Import from HomeBank…**, then choose a `.xhb` file |
| Disable a rule temporarily | Untick it in **Manage → Rules…** |
| Navigate ledger rows | `↑` / `↓`; **Home/End** for newest/oldest |
| Open a ledger transaction | `Enter` on the selected row |
| Return to the last edited transaction | Reopen that account's ledger; the row is selected automatically |
| Delete a ledger transaction | `Delete` on the selected row |
| Reorder same-day ledger transactions | Select one or more rows from the same day and press `Ctrl+Up` / `Ctrl+Down` (or **Edit → Move Transaction Up/Down**) |
| Link a refund to its purchase | Select the purchase and refund row(s), then **Edit → Link Refund to Purchase…** (or right-click); select refund(s) only to pick from ranked purchase suggestions |
| Jump to / unlink a refund | Select a linked row and use **Edit → Open Linked Transaction** or **Edit → Unlink Refund** |
| Close the account ledger | `Escape` (or `Ctrl+W`) |
| Show or hide ledger columns | Press the bracketed number in the header (`1`–`9`, `0` for 10, `-` for 11) with the ledger table focused, or use **View → Columns** in an account ledger |
| Combine Income and Expense | **View → Combine Income and Expense** in an account ledger |
| Filter the strip | The **All** account combo and the filter icon |
| Change chart period | The combo in each chart footer |
| Import / export | `Ctrl+I` opens the import menu (CSV, Airbnb, Booking, Banamex, Mercado Pago); `Ctrl+E` exports CSV |
| Revert the last import | **File → Import Transactions → Revert Last Import…** |
| Uncheck several import rows | Select them with `Ctrl`/`Shift`-click in the preview, then press `Space` or use **Uncheck selected** |
| Import without automatic rules | Untick **Apply automatic assignment rules** in the import dialog |
| Open another database | **File → Open Database…** or `Ctrl+O` |
| Save a copy elsewhere | **File → Save Database As…** or `Ctrl+Alt+S` |
| View activity history | **File → View Activity History** |
| Save activity history as | **File → Save Activity History As…** or `Ctrl+Shift+S` |
| Refresh | `F5` |
| Preferences | `Ctrl+,` |
| Show the keyboard shortcut list | `Ctrl+K` anywhere in the app, or **Help → Keyboard Shortcuts** |
| Search the docs / knowledge base | Press `?` anywhere outside a text field, or use **Help → Knowledge Base (?)** |

In the account list: **↑/↓** move, **Home/End** jump, **Enter** opens the ledger. In the ledger: **↑/↓** move, **Home/End** jump, **Ctrl+F** focuses the search box, **Enter** opens the selected transaction, **Delete** removes it, **Ctrl+R** reconciles the selection, **Ctrl+Z** undoes the last change, and **Escape** closes the ledger. In the transaction window: **Enter** saves, **Tab** moves, **Alt+E/I/T** or **Ctrl+E/I/T** switches type and **Ctrl+0–5** sets status. **Escape** cancels. The home strip also supports **↑/↓** and **Enter** (edit scheduled / open future or remind rows). **Ctrl+R** in the main window opens the report window, where **Ctrl+1/2/3/4** switch table, pie, bar and Sankey views and **F5** refreshes.

Press **Ctrl+K** anywhere in LetoBank — including modal dialogs such as the transaction editor — to open a searchable list of every shortcut, grouped by context (Global, Accounts list, Account ledger, Transaction window, Categories, Reports and Budgets). Type to filter by shortcut, context or action; **Esc** closes the list. Press **?** (Shift+/) anywhere outside a text-input field — or choose **Help → Knowledge Base (?)** — to search the built-in documentation: type words such as `revert import` to see matching topics, use **↑/↓** to browse results, and read the rendered article beside them. The knowledge base is built from this README and is bundled with the app; while typing in a search box, memo, amount, path or other text field, `?` is typed normally instead of opening the dialog.

### CSV format

```csv
date,account,payee,category,memo,amount,cleared,reconciled,remind,flagged,voided,payment,number,tags
2026-11-06,eCash,Coffee,alimentos,Morning coffee,-85.50,yes,no,no,no,Cash,,
2026-11-07,Banamex,Client payment,Ingresos,Invoice 104,12000.00,yes,yes,no,no,,1042,work
```

`date`, `amount` and `memo` are required; missing accounts/categories are created during import, and category text may be a `parent : child` label, which builds the subcategory automatically. Dates may be `YYYY-MM-DD`, `MM/DD/YYYY` or `DD/MM/YYYY`. Status, payment, number and tags columns are optional for older CSVs. Imports also accept HomeBank-style headers (`Fecha`, `Importe`, `Beneficiario`, `Memo`, `Pago`, `Número`, `Categoría`, `Etiquetas`), and a file without an Account column is imported into the account selected in the import dialog. Header mappings can be edited in the dialog and are remembered per header set.

## LAN sync (Android companions)

LetoBank accepts transactions from **LetoBank GO** and meter readings from
**LetoMeter** on the same network, so the phone apps only have to capture and
queue. The transaction companion lives in
[`letobankGO`](https://github.com/letoloke/letobankGO); the OCR utilities
companion is in the `letometer` Android project. The endpoint starts with the
app and prints its address and token:

```
LAN sync: http://192.168.1.165:8787  token: xeynVrqQfdPeXGgbcBsrahmmNRAw0eJA
```

The port and token live in `~/.config/contapy/config.json` (`sync_port`, default `8787`, and `sync_token`, generated on first launch). Set `"sync_enabled": false` to turn the endpoint off. It listens only while LetoBank is running, is plain HTTP and is meant for a trusted LAN — there is no TLS and no cloud hop.

**Tools → Connect LetoBank GO (QR)…** shows a scannable QR code plus copyable address/token values. The QR encodes a `letobankgo://connect?...` deep link; open **Settings → Scan QR code** in LetoBank GO to pair without typing the token. **Tools → Connect LetoMeter (QR)…** shows the same server/token with a `letometer://connect?...` link for LetoMeter's Settings → Scan QR code. You can still paste the terminal values manually.

Request with `X-Sync-Token: <token>` (or `Authorization: Bearer <token>`):

- `GET /api/ping` — liveness plus version.
- `GET /api/meta` — accounts, categories (`Parent : Child` labels), payees, payments, tags, allowed statuses and `utility_meters` (stable UUID, name, kind, property, unit, meter number, cycle, latest reading) for populating the phone forms.
- `POST /api/transactions` — `{"transactions": [...]}` or a bare JSON array; up to 500 rows per request.
- `POST /api/utility-readings` — `{"readings": [...]}` or a bare JSON array; up to 500 readings per request.

```json
{
  "transactions": [
    {
      "uuid": "0f7c...e91",
      "date": "2026-11-26",
      "account": "eCash",
      "payee": "Coffee shop",
      "category": "Food : Coffee",
      "amount": -85.5,
      "memo": "Morning coffee",
      "payment": "Cash",
      "number": "",
      "tags": "coffee",
      "status": "cleared"
    }
  ]
}
```

- `uuid` is required and makes retries safe: re-sending an accepted row returns `duplicate` and changes nothing, so the phone can keep its queue until it gets a 200.
- `date` is ISO `YYYY-MM-DD`; a negative `amount` is an expense, a positive one is income.
- `account` must match an existing account name (case-insensitive); unknown categories are created, like CSV import does.
- `status` is one of `none`, `cleared`, `reconciled`, `remind`, `flagged`, `voided` (default `cleared`). Add `"apply_rules": false` to skip the automatic assignment rules for a batch.
- The response lists a per-row result (`inserted`, `duplicate` or `error` with a reason) and totals. Rows are independent: one bad row does not block the rest, and `503` means the database was busy — retry later.
- Accepted rows appear in the dashboard immediately and carry a session-only blue **GO** badge in the ledger; the desktop store adds a stable `uuid` to every transaction (existing rows are backfilled on open).

### LetoMeter readings

LetoMeter posts confirmed meter readings to `POST /api/utility-readings`:

```json
{
  "readings": [
    {
      "uuid": "f0a1...9c3e",
      "meter_uuid": "1b7c...aa10",
      "taken_on": "2026-12-16",
      "value": 45678.2,
      "note": "morning photo",
      "source": "LetoMeter",
      "ocr_text": "CFE Medidor\n0045678.2 kWh",
      "ocr_confidence": 0.91
    }
  ]
}
```

- `uuid` makes retries idempotent (`inserted` / `duplicate`), and `meter_uuid` (or a case-insensitive `meter` name fallback) must match a meter in **Tools → Utilities…**.
- Reading dates use ISO `YYYY-MM-DD`; a second reading for the same meter and date is rejected with a clear error so the desktop value is never silently overwritten.
- `ocr_text` is kept for audit/debugging; `value` is always the number the user confirmed in LetoMeter. Photos remain on the phone.
- Accepted readings appear in the Utilities window immediately and are written to `utility_readings`; existing meters and readings get stable UUIDs on migration.

## How it works

```
main.py                     launcher
contapy/
  app.py                    QApplication, icon, screenshot mode
  config.py                 remembers the last database outside the DB
  dates.py                  selectable date display formats
  main_window.py            chrome, menus, actions, refresh
  db.py                     SQLite schema, balances, reports, CSV
  lansync.py                LAN HTTP endpoint for the phone companion
  seed.py                   deterministic reference-shaped demo data
  omarchy.py                reads Omarchy colors.toml, derives semantic tokens
  theme.py                  Qt tokens, stylesheet, palette, font selection
  fontawesome.py            bundled Font Awesome glyph loading and rendering
  models.py                 small dataclasses
  widgets/
    accounts.py             custom-painted account tree and footer
    charts.py               donut, bars, card chrome
    scheduled.py            tabs, table and action bar
    ledger.py               HomeBank-style account ledger window
    dialogs.py              transaction/account/preferences dialogs
    toolbar.py              Font Awesome shortcut toolbar
    icons.py                themed glyph icons with painted fallbacks
    reports.py              report window, table/pie/bar views
tests/test_store.py         headless ledger tests
tests/test_omarchy.py       palette parsing, dark/light tokens and fallbacks
```

- **All charts are custom-painted** with `QPainter`; there is no matplotlib or QtCharts dependency.
- **Window-name watermarks** are installed app-wide: a small badge follows each main window or dialog's top-right corner, shows its internal class name, and copies that name on click.
- **Balances are derived from posted transactions**, never stored as display-only snapshots. *Reconciled* and *Cleared* use the transaction statuses; *Future* adds already-posted future-dated transactions. Voided transactions are kept in the ledger but never contribute to balances or reports. Unposted schedule rows live in the scheduled strip until you post them.
- **Alert triangles are derived too**: an account shows one while it has posted, past-dated transactions that are not reconciled. Reconcile them in the ledger (or clear future entries when they arrive) to make the marker disappear.
- **Charts are portfolio-wide**; selecting an account highlights it for editing / opening its ledger without filtering the reports, matching the reference’s state.
- The demo data uses a deterministic generator relative to “today”; a fresh seed lands on the reference totals, including the $167,248.99 rolling donut.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Seven hundred and seventy-five tests cover electricity/water meter storage, reading maths, leak and excess-use alerts, bill estimates, advisory one-to-one utility bill links and migrations, missing-payee/untagged ledger highlighting, post-rule duplicate matching, locked rule/template memos and the shared status column, LetoMeter reading sync and pairing, the reference balances, the rolling donut total and income breakdown, selectable date formats and their default, the saved ledger status filter including the No tags view, bulk ledger editing with mixed-value warnings, ledger undo, sortable ledger columns with selection restoration, drag-reordered columns with persistence and reset, day-boundary dividers in the ledger, globally hidden yet scrollable scrollbars, btop-style titled dashboard frames, scrollable Preferences with cyan-default themed dividers, app-wide wheel-safe input controls, numbered ledger column headers with ledger-only digit toggle shortcuts, customizable transaction edit sounds with mutation hooks, the ledger last-import filter, number column, remembered column visibility and combined Amount mode, selected sums including voided rows, post-edit reselection with active-filter preservation and account following, reopening a ledger on the last edited transaction, ledger transaction copy/paste, bare-number amount/memo search and amount expressions, memo and amount and transaction-ID clipboard, persisted same-day transaction ordering with Ctrl+Up/Down, linked refunds with ranked candidates, partial refunds, ledger badges, undo-safe unlink/delete/void and report/budget netting, the E edit shortcut, rule search and applying rules to existing ledger transactions with modified-count feedback, saved templates (storage and order, editor round-trips, status assignment and migration, manager search, duplication and deletion, template-picker arrow navigation and Enter-to-apply, applying a chosen template, per-field overwrite/fill-empty, tags fill/append/overwrite, memo-lock migration, transfer/split skipping and ledger integration), payee CRUD and reassignment, strict payee/category typing, category autocomplete focus, payee-based category prefill without overwriting chosen or loaded categories, Markdown activity history, database switching, Ctrl+R reconciliation in the ledger and transaction editor, split transactions (storage, editing, balanced allocation, ledger children, reports, budgets, category lists and undo), income-to-transfer direction and account restoration, uncategorized category highlighting, transfer and voided category labels, permanent transfer tags with migration, responsive account-sidebar columns, exact-amount highlighting for voiding, reconcile-only matching, and the read-only 7-day-before matching-subset highlight with its Alt+V/Alt+H hints, assignment rules (multiple conditions with ANY/ALL, missing-rule creation from search, memo/payee matching, case sensitivity, regular expressions, amount operators and AND/OR, overwrite versus fill-empty, storage, add and import integration and the rules dialogs), subcategories (typed creation in the editor and imports, storage, reports, budgets, category transaction lists with header sorting and editing, voided-row toggle, transaction counts with parent roll-up and split de-duplication, name/count sorting, search, single and multi-category deletion, E confirmation, Enter-to-edit and the Expense/Income manager tabs), monthly budgets with configurable period start days and six-month budget trends, personal credit contracts with amortization, Mercado Pago contract-table import, transfer payments with automatic installment matching, late fees, early payments, automatic loan-account reconciliation and configurable alerts, interactive chart drill-down (dashboard slices and months, report category and uncategorized transaction lists with date/account/search filters, non-category row selection, transfer exclusion from reports, Sankey account-to-group flows with Other folding), app-wide internal-window-name watermarks with click-to-copy behavior, the dashboard budgets panel beside the scheduled strip, posting schedules, running ledger balances, reconciled/cleared transitions, voided transactions, unreconciled-account alerts, the searchable Ctrl+K shortcut list and its application-wide action (including modal dialogs), the ? knowledge base documentation search (revert-import topics, accent-insensitive matching, text-field pass-through, Help menu action and bundled docs), HomeBank automatic-assignment import (conditions, payees, categories, payments, tags, notes, overwrite flags, duplicates and invalid references), the 70-row HomeBank bank-CSV import, Airbnb transaction conversion with `Monto` reconciliation, custom and remembered header mappings with Memo required and optional fields hidden, the Ctrl+I import menu, sortable import previews with bulk row selection/checking, memo-as-payee defaulting off, session-only NEW badges for imported rows, GO badges for LetoBank GO imports and EDIT badges for modified rows, pre-import database backups, reverting the last main-window import (including split and transfer rows), CSV round-trips, occurrence-aware duplicate detection including tiny same-memo amounts, same-date 0.90 tolerance and repeated valid import rows, report aggregation, remind flags, demo reset, the Booking/Sabee consolidation, Banamex HTML statement conversion, Nubank credit-card PDF statement conversion, Mercado Pago PDF statement conversion (including installment memos, opening-balance skipping, year rollover, and non-statement PDF skipping), and Omarchy palette parsing, theme discovery and fallbacks (dark, light, contrast), the LetoBank CLI terminal theme and its monospace/zero-radius styling, the Mercado Pago CSV export transform with optional external-reference memos, Mercado Pago Actividad HTML activity conversion and import routing, saved theme snapshots, tiled/floating ledger windows, linked donut/report hover, platform-aware config/data paths, the startup database chooser, temporary-path guard, the superfile-style LetoBank file chooser with bookmark-first focused sidebar and its Qt/portal fallbacks for opens, multi-selects and saves, the desktop launcher entry and clean widget teardown at exit, the strict single-instance OS-lock guard and database forwarding, the bundled LetoBank mark and multi-size app icon, the updater command, Windows asset bundling, the portable setup backup archive, multi-document imports that combine same-structure files and reject mismatched columns, accent-insensitive search across every search box, the screen-height-aware Preferences dialog, credit-card statement signs and net totals, credit-card transfer matching in the import preview, source→target transfer labels in the ledger, and the LAN sync endpoint (token auth, idempotent ingest, row-level validation errors and the HTTP round-trip), and QR pairing deep links.

## Notes / limitations

- One currency; amounts display with `$`, and the transaction editor labels the configured code (`MXN` by default). No bank syncing — the LAN companion endpoint only accepts what the phone sends.
- Schedules are one-off; there is no recurrence engine yet.
- HomeBank's Budget/Statistics report windows are not implemented yet.
- Internal transfers are stored as two linked legs; CSV export writes those legs separately, and re-importing does not relink them.
- The UI is English while the seeded demo data is Spanish, mirroring the reference.
- Written and tested on Linux/Wayland with Python 3.14, PySide6 6.12 and Qt 6.12; a PyInstaller bundle is built for Windows by GitHub Actions and should run on any recent Windows 10/11.
- HomeBank's own file format (`.xhb`) and QIF/OFX/QFX imports are not supported yet; data lives in SQLite.
