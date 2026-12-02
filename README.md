# Sales Analytics Flask Project

## Requirements
- Python 3.10 or newer
- MySQL Server

## Setup on Windows (PowerShell)

1. Open this folder in VS Code.
2. Create and activate a virtual environment:

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

3. Install dependencies:

   ```powershell
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

4. Create the MySQL database once:

   ```sql
   CREATE DATABASE sales_analytics;
   ```

5. Check the `.env` file and set your own MySQL connection values:

   ```env
   MYSQL_HOST=localhost
   MYSQL_USER=root
   MYSQL_PASSWORD=your_mysql_password
   MYSQL_DATABASE=sales_analytics
   SECRET_KEY=replace-with-a-long-random-secret
   ```

6. Start the application:

   ```powershell
   python app.py
   ```

7. Open `http://127.0.0.1:5000` in your browser.

## Upload limits
- Supported formats: `.xlsx`, `.xls`, `.csv`
- Maximum file size: 100 MB
- Maximum rows: 10,000
- Maximum columns: 50

## Learning workflow
Learning Home -> Learning Process -> Preprocessing / Processing / EDA -> Select an operation.
Operations use the latest dataset stored in MySQL. Operations marked as changes update the stored dataset; analysis operations do not modify it.

## Important
Do not share your `.env` file. It may contain your database password and Flask secret key.
