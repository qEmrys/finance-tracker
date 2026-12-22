# finance-tracker

Shows where the money goes. Card transactions from [Monobank](https://www.monobank.ua/) are synced into a local SQLite database, get a category, and are ready to be explored in a Jupyter notebook. No manual statement exports, and the data never leaves your computer.

- **Automatic sync** of the UAH black and white cards through the read-only Monobank personal API: full history on the first run, then small incremental updates.
- **Resumable**: progress is saved after every statement window, so a closed laptop or Ctrl+C does not restart the history.
- **Categories** from your own merchant rules first, then from the merchant category code (MCC).
- **Internal transfers** between your own cards are detected and excluded from spending.
- **Cancelled payments** are matched with their cancellations and excluded from spending too.

```sql
select category, sum(amount) as uah from v_spending where date >= '2025-06-01' group by category order by uah desc;
```

```
category            uah
------------------  -------
groceries           6240.5
transfers_out       5000.0
cafes_restaurants   1815.0
transport            742.0
```

*(synthetic data)*

## How it works

```
Monobank API ──> monobank.py ──> core.py ──> SQLite ──> v_transactions, v_spending ──> Jupyter
                 rate limit,     windows,      ▲
                 retries         resume        └── categories.py, transfers.py, cancellations.py
```

- The API returns at most 31 days per request and allows one request per minute. The first sync walks back window by window until it meets several empty windows in a row or the bank refuses an older period. A year of history for two cards takes about 25 minutes.
- Later runs re-read the last two days as well, because card holds change after the fact. Transactions are upserted by id.
- `core.py` depends only on a small protocol (`source.py`), so the sync logic is tested with an in-memory bank.
- Amounts are stored as integer kopiykas, and the original JSON of every transaction is kept in `transactions.raw`.

Stack: Python 3.12+, httpx, SQLite, uv, pytest, ruff.

## Installation

Requires [uv](https://docs.astral.sh/uv/). The commands are for Windows PowerShell.

```powershell
git clone https://github.com/qEmrys/finance-tracker
cd finance-tracker
uv sync
copy .env.example .env
notepad .env
```

| Key | Meaning |
|---|---|
| `MONO_TOKEN` | personal token from https://api.monobank.ua/ |
| `DATA_DIR` | database, logs and category rules; `./data` by default, ignored by git |
| `CATEGORY_RULES` | optional path to the merchant rules, `category_rules.toml` in `DATA_DIR` by default |

## Usage

Sync once and exit:

```powershell
uv run python -m finance_tracker.sync
```

The result of every run is stored in the `runs` table, and the log is in `finance-tracker.log` in `DATA_DIR`.

### Category rules

```powershell
copy category_rules.example.toml data\category_rules.toml
notepad data\category_rules.toml
uv run python -m finance_tracker.categorize
```

The last command recalculates the categories, internal transfers and cancellations of all stored transactions. The available categories are the keys of `MCC_CATEGORIES` in [categories.py](src/finance_tracker/categories.py), plus `income` and `other`. `internal` is assigned automatically.

### Analysis

```python
import sqlite3
import pandas as pd

conn = sqlite3.connect("data/finance.sqlite3")
spending = pd.read_sql("select * from v_spending", conn, parse_dates=["datetime", "date"])
spending.groupby("category")["amount"].sum().sort_values(ascending=False)
```

`v_spending` has only expenses, with positive amounts and without internal transfers and cancelled payments. `v_transactions` has everything, with signed amounts; filter it by `is_internal` and `is_cancelled` when you look at income. Both use UAH and Europe/Kyiv time.

## Schedule (Windows)

Run the sync every 10 minutes, replacing `C:\path\to` with a path without spaces:

```powershell
schtasks /Create /TN "finance-tracker sync" /SC MINUTE /MO 10 /TR "C:\path\to\finance-tracker\.venv\Scripts\pythonw.exe -m finance_tracker.sync"
```

By default, Task Scheduler does not start a new instance while the previous one is running, which is exactly what the long first sync needs. It also does not run tasks on battery power by default. To allow that on a laptop:

```powershell
Set-ScheduledTask -TaskName "finance-tracker sync" -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew)
```

## Development

```powershell
uv run ruff format --check
uv run ruff check
uv run pytest
```

The tests use synthetic data only and need neither a token nor network access.

---

Built with Claude Code from the owner's specifications and under the owner's review.
