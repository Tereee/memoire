Clean each of the eight `data/raw/sales_*.csv` files into `data/clean/`, using the same file name. Only the `sales_*.csv` files are part of this task.

Cleaning rules:
1. Remove rows that are exact duplicates of an earlier row; keep the first occurrence.
2. Remove rows whose `amount` is empty.
3. Rewrite every `date` as `YYYY-MM-DD`. Input dates use one of three formats: `YYYY-MM-DD`, `DD/MM/YYYY` or `YYYY/MM/DD`.
4. Keep the header, the columns and the order of the remaining rows unchanged.

Then write `data/clean/REPORT.md` with one line per file, in the form `sales_north.csv: 16 rows in, 12 rows out` (data rows, header excluded).

Use the `check_clean` tool to validate your work. When everything is done, call `submit` with a short report.
