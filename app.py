
import os
import uuid
import json
import re
from datetime import datetime, date
from pathlib import Path

import pandas as pd
import numpy as np

from flask import (
    Flask, render_template, request,
    redirect, url_for, flash
)

from werkzeug.utils import secure_filename

from sqlalchemy import (
    create_engine, Column, Integer, String,
    DateTime, ForeignKey, JSON, Text
)
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import URL

from dotenv import load_dotenv


# -----------------------------
# 1. Flask Configuration
# -----------------------------

load_dotenv()

app = Flask(__name__)

app.secret_key = os.getenv(
    "SECRET_KEY", "change-this-secret-key"
)

app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

UPLOAD_FOLDER = "uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ALLOWED_EXTENSIONS = {"xlsx", "xls", "csv"}

MAX_ROWS = 10000
MAX_COLUMNS = 50


# -----------------------------
# 2. MySQL Configuration
# -----------------------------

database_url = URL.create(
    drivername="mysql+pymysql",
    username=os.getenv("MYSQL_USER", "root"),
    password=os.getenv("MYSQL_PASSWORD", ""),
    host=os.getenv("MYSQL_HOST", "localhost"),
    database=os.getenv("MYSQL_DATABASE", "sales_analytics"),
)

engine = create_engine(
    database_url,
    pool_pre_ping=True
)

SessionLocal = sessionmaker(bind=engine)

Base = declarative_base()


# -----------------------------
# 3. Database Models
# -----------------------------

class Dataset(Base):

    __tablename__ = "datasets"

    id = Column(Integer, primary_key=True)

    filename = Column(String(255), nullable=False)

    total_rows = Column(Integer)

    total_columns = Column(Integer)

    uploaded_at = Column(
        DateTime,
        default=datetime.utcnow
    )

    columns_info = Column(JSON)


class DatasetRow(Base):

    __tablename__ = "dataset_rows"

    id = Column(Integer, primary_key=True)

    dataset_id = Column(
        Integer,
        ForeignKey("datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    row_data = Column(JSON, nullable=False)


# Create database tables
Base.metadata.create_all(engine)


# -----------------------------
# 4. File Validation
# -----------------------------

def allowed_file(filename):

    return (
        "." in filename and
        filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


# -----------------------------
# 5. Read Excel / CSV
# -----------------------------

def read_dataset(filepath, extension):

    if extension == "csv":

        return pd.read_csv(
            filepath,
            encoding="utf-8-sig"
        )

    elif extension == "xlsx":

        return pd.read_excel(
            filepath,
            engine="openpyxl"
        )

    elif extension == "xls":

        return pd.read_excel(
            filepath,
            engine="xlrd"
        )

    raise ValueError("Unsupported file format")


# -----------------------------
# 6. Data Validation
# -----------------------------

def validate_dataframe(df):

    if df.empty:
        raise ValueError("Uploaded file contains no data.")

    df.columns = [
        str(col).strip()
        for col in df.columns
    ]

    if any(not col for col in df.columns):
        raise ValueError("Column names cannot be empty.")

    if df.columns.duplicated().any():
        raise ValueError("Duplicate column names found.")

    if df.dropna(how="all").empty:
        raise ValueError("Dataset contains only empty rows.")

    if len(df) > MAX_ROWS:
        raise ValueError(f"Dataset has {len(df):,} rows. Maximum allowed is {MAX_ROWS:,}.")

    if len(df.columns) > MAX_COLUMNS:
        raise ValueError(f"Dataset has {len(df.columns)} columns. Maximum allowed is {MAX_COLUMNS}.")

    return df

# -----------------------------
# 7. Convert Pandas Values
#    into MySQL JSON-safe values
# -----------------------------

def convert_value(value):

    if pd.isna(value):
        return None

    if isinstance(value, (pd.Timestamp, datetime, date)):

        return value.isoformat()

    if isinstance(value, np.generic):

        value = value.item()

    if isinstance(value, float) and not np.isfinite(value):

        return None

    return value


def dataframe_to_records(df):

    records = []

    for record in df.to_dict(orient="records"):

        clean_record = {
            str(key): convert_value(value)
            for key, value in record.items()
        }

        records.append(clean_record)

    return records


# -----------------------------
# 8. Home / Upload Page
# -----------------------------

@app.route("/")
def home():

    return render_template("upload.html")


# -----------------------------
# 9. Upload Dataset
# -----------------------------

@app.route("/upload", methods=["POST"])
def upload():

    filepath = None
    db = SessionLocal()

    try:

        if "file" not in request.files:

            flash("Please select a file.", "danger")

            return redirect(url_for("home"))

        file = request.files["file"]

        if file.filename == "":

            flash("No file selected.", "danger")

            return redirect(url_for("home"))

        if not allowed_file(file.filename):

            flash(
                "Only XLSX, XLS and CSV files are allowed.",
                "danger"
            )

            return redirect(url_for("home"))

        original_filename = secure_filename(file.filename)

        extension = original_filename.rsplit(
            ".", 1
        )[1].lower()

        # Generate unique filename
        unique_filename = (
            str(uuid.uuid4()) + "." + extension
        )

        filepath = os.path.join(
            UPLOAD_FOLDER,
            unique_filename
        )

        file.save(filepath)

        # Read with Pandas
        df = read_dataset(filepath, extension)

        # Validate dataset
        df = validate_dataframe(df)

        # Prepare JSON records
        records = dataframe_to_records(df)

        # Create dataset metadata
        new_dataset = Dataset(

            filename=original_filename,

            total_rows=len(df),

            total_columns=len(df.columns),

            columns_info=[
                {
                    "column": str(col),
                    "dtype": str(df[col].dtype),
                    "missing_values": int(df[col].isna().sum())
                }
                for col in df.columns
            ]
        )

        db.add(new_dataset)

        # Get generated dataset ID
        db.flush()

        dataset_id = new_dataset.id

        # Insert rows in batches
        for start in range(0, len(records), 500):

            batch = records[start:start + 500]

            db.add_all([
                DatasetRow(
                    dataset_id=dataset_id,
                    row_data=row
                )
                for row in batch
            ])

        # Save everything together
        db.commit()

        flash(
            "Dataset uploaded and saved successfully!",
            "success"
        )

        return redirect(
            url_for(
                "preview",
                dataset_id=dataset_id
            )
        )

    except ValueError as e:

        db.rollback()

        flash(str(e), "danger")

        return redirect(url_for("home"))

    except SQLAlchemyError:

        db.rollback()

        app.logger.exception("MySQL database error")

        flash(
            "Database error. Check your MySQL connection.",
            "danger"
        )

        return redirect(url_for("home"))

    except Exception:

        db.rollback()

        app.logger.exception("Upload error")

        flash(
            "Unable to process file. Check the file format and data.",
            "danger"
        )

        return redirect(url_for("home"))

    finally:

        db.close()

        if filepath and os.path.exists(filepath):
            # Keep successfully uploaded source files.
            # Remove failed uploads.
            pass


# -----------------------------
# 10. Dataset Preview
# -----------------------------

@app.route("/preview/<int:dataset_id>")
def preview(dataset_id):

    db = SessionLocal()

    try:

        dataset = db.query(Dataset).filter_by(
            id=dataset_id
        ).first()

        if dataset is None:

            flash("Dataset not found.", "danger")

            return redirect(url_for("home"))

        rows = db.query(DatasetRow).filter_by(
            dataset_id=dataset_id
        ).order_by(
            DatasetRow.id
        ).limit(10).all()

        # Pandas preview
        df = pd.DataFrame(
            [row.row_data for row in rows]
        )

        columns = df.columns.tolist()

        data = df.astype(object).where(
            pd.notna(df), None
        ).values.tolist()

        return render_template(
            "preview.html",
            dataset=dataset,
            columns=columns,
            data=data
        )

    except SQLAlchemyError:

        app.logger.exception("Preview database error")

        flash("Unable to load dataset preview.", "danger")

        return redirect(url_for("home"))

    finally:

        db.close()


# -----------------------------
# 11. Error Handling
# -----------------------------

@app.errorhandler(413)
def file_too_large(error):

    flash(
        "File too large. Maximum upload size is 100 MB.",
        "danger"
    )

    return redirect(url_for("home"))


@app.errorhandler(404)
def page_not_found(error):

    return "Page not found", 404

@app.route("/base")
def view_base():
    return render_template("base.html")

@app.route("/learn")
def learn_home():
    return render_template("learning/index.html")



# -----------------------------
# Learning Process: real dataset operations
# -----------------------------

PROCESS_STEPS = [
    {
        "id": "preprocessing",
        "number": "01",
        "title": "Data Preprocessing",
        "description": "Prepare column names and remove unwanted data before analysis.",
        "operations": [
            ("fix-column-names", "Fixing column names", "Convert column names into clean, consistent names such as order_date or total_sales."),
            ("strip-spaces", "Strip unwanted spaces", "Remove leading and trailing spaces from text values and column names."),
            ("remove-special-characters", "Remove unwanted special characters", "Clean special characters from column names while preserving readable names."),
            ("remove-unwanted-columns", "Remove unwanted columns", "Remove empty columns and automatically generated Unnamed columns."),
            ("remove-duplicate-columns", "Remove duplicated columns", "Find columns that contain exactly the same values and keep one copy.")
        ]
    },
    {
        "id": "processing",
        "number": "02",
        "title": "Data Processing",
        "description": "Inspect data types, missing values, outliers and duplicate records.",
        "operations": [
            ("split-data-types", "Split categorical and numerical columns", "Identify categorical, numerical and date-like columns in the uploaded dataset."),
            ("check-outliers-skewness", "Check outliers and skewness", "Calculate outlier counts and skewness for numerical columns."),
            ("fix-skew-outliers", "Fix skewness and outliers", "Cap numerical outliers using the IQR range and apply log1p to strongly right-skewed non-negative columns. This changes the stored dataset."),
            ("fill-missing-values", "Fill NaN values", "Fill numerical missing values with the median and categorical missing values with the mode."),
            ("describe-data", "Describe and analyse data", "Generate descriptive statistics from the actual uploaded dataset."),
            ("fill-relative-values", "Fill relative values", "Fill missing values using the previous/next available value in each column."),
            ("remove-duplicate-rows", "Remove duplicated rows", "Remove duplicate records from the stored dataset.")
        ]
    },
    {
        "id": "eda",
        "number": "03",
        "title": "Exploratory Data Analysis (EDA)",
        "description": "Explore distributions, relationships, trends and categorical variables.",
        "operations": [
            ("univariate-analysis", "Univariate analysis", "Analyse each column individually using distributions and summary statistics."),
            ("multivariate-analysis", "Multivariate analysis", "Compare multiple numerical columns to understand combined patterns."),
            ("correlation-analysis", "Correlation analysis", "Calculate pairwise correlations between numerical columns."),
            ("find-trends", "Finding trends", "Inspect time-based patterns when the dataset contains date and numerical columns."),
            ("plots", "Plots", "Prepare actual-data chart values for numerical and categorical columns."),
            ("multicollinearity", "Finding multicollinearity effects", "Identify highly correlated numerical column pairs."),
            ("categorical-encoding", "Categorical column encoding", "Convert categorical columns into numeric indicator columns using one-hot encoding.")
        ]
    }
]

def get_latest_dataset(db):
    return db.query(Dataset).order_by(Dataset.id.desc()).first()

def load_dataset_dataframe(db, dataset):
    stored_rows = db.query(DatasetRow).filter_by(
        dataset_id=dataset.id
    ).order_by(DatasetRow.id).all()
    return pd.DataFrame([row.row_data for row in stored_rows])

def save_dataset_dataframe(db, dataset, df):
    db.query(DatasetRow).filter_by(dataset_id=dataset.id).delete(
        synchronize_session=False
    )
    records = dataframe_to_records(df)
    for start in range(0, len(records), 500):
        db.add_all([
            DatasetRow(dataset_id=dataset.id, row_data=row)
            for row in records[start:start + 500]
        ])
    dataset.total_rows = len(df)
    dataset.total_columns = len(df.columns)
    dataset.columns_info = [
        {
            "column": str(col),
            "dtype": str(df[col].dtype),
            "missing_values": int(df[col].isna().sum())
        }
        for col in df.columns
    ]

def operation_result(slug, df):
    numeric_cols = df.select_dtypes(include=np.number).columns.tolist()
    categorical_cols = df.select_dtypes(include=["object", "category", "bool"]).columns.tolist()
    date_cols = [
        col for col in df.columns
        if pd.api.types.is_datetime64_any_dtype(df[col])
        or "date" in str(col).lower()
        or "time" in str(col).lower()
    ]
    result = []
    if slug == "split-data-types":
        result = [{"Column": c, "Detected type": "Numerical"} for c in numeric_cols]
        result += [{"Column": c, "Detected type": "Categorical"} for c in categorical_cols]
        result += [{"Column": c, "Detected type": "Date / time candidate"} for c in date_cols if c not in numeric_cols and c not in categorical_cols]
    elif slug == "check-outliers-skewness":
        for col in numeric_cols:
            series = pd.to_numeric(df[col], errors="coerce").dropna()
            if series.empty:
                continue
            q1, q3 = series.quantile([0.25, 0.75])
            iqr = q3 - q1
            count = int(((series < q1 - 1.5 * iqr) | (series > q3 + 1.5 * iqr)).sum())
            result.append({"Column": col, "Outlier count (IQR)": count, "Skewness": round(float(series.skew()), 4) if len(series) > 2 else "Not enough values"})
    elif slug == "describe-data":
        summary = df.describe(include="all").transpose().reset_index().rename(columns={"index": "Column"})
        result = summary.replace({np.nan: None}).to_dict(orient="records")
    elif slug == "univariate-analysis":
        for col in df.columns:
            if col in numeric_cols:
                s = pd.to_numeric(df[col], errors="coerce")
                result.append({"Column": col, "Type": "Numerical", "Count": int(s.count()), "Mean": convert_value(s.mean()), "Median": convert_value(s.median()), "Min": convert_value(s.min()), "Max": convert_value(s.max())})
            else:
                top = df[col].astype("string").mode(dropna=True)
                result.append({"Column": col, "Type": "Categorical", "Unique values": int(df[col].nunique(dropna=True)), "Most common": str(top.iloc[0]) if not top.empty else "No values"})
    elif slug in ("multivariate-analysis", "correlation-analysis", "multicollinearity"):
        corr = df[numeric_cols].corr(numeric_only=True) if len(numeric_cols) >= 2 else pd.DataFrame()
        if slug == "correlation-analysis" and not corr.empty:
            result = [{"Column": c, **{str(k): convert_value(v) for k, v in corr[c].items()}} for c in corr.columns]
        elif slug == "multicollinearity" and not corr.empty:
            for i, col_a in enumerate(corr.columns):
                for col_b in corr.columns[i + 1:]:
                    value = corr.loc[col_a, col_b]
                    if pd.notna(value) and abs(value) >= 0.8:
                        result.append({"Column 1": col_a, "Column 2": col_b, "Correlation": round(float(value), 4)})
        elif slug == "multivariate-analysis":
            result = [{"Column": c, "Mean": convert_value(df[c].mean()), "Std": convert_value(df[c].std()), "Correlation partners": int(corr[c].abs().gt(0.5).sum() - 1) if not corr.empty else 0} for c in numeric_cols]
    elif slug == "categorical-encoding":
        result = [{"Encoded / retained column": str(col), "Data type": str(df[col].dtype)} for col in df.columns]
    elif slug == "find-trends":
        for col in date_cols:
            parsed = pd.to_datetime(df[col], errors="coerce")
            result.append({"Date column": col, "Valid date values": int(parsed.notna().sum()), "Earliest": str(parsed.min()) if parsed.notna().any() else "-", "Latest": str(parsed.max()) if parsed.notna().any() else "-"})
        for col in numeric_cols:
            result.append({"Numerical column": col, "First value": convert_value(df[col].iloc[0]) if len(df) else None, "Last value": convert_value(df[col].iloc[-1]) if len(df) else None})
    elif slug == "plots":
        for col in numeric_cols:
            s = pd.to_numeric(df[col], errors="coerce").dropna()
            if not s.empty:
                result.append({"Column": col, "Chart suggestion": "Histogram / box plot", "Minimum": convert_value(s.min()), "Maximum": convert_value(s.max()), "Mean": convert_value(s.mean())})
        for col in categorical_cols:
            counts = df[col].astype("string").value_counts(dropna=False).head(10)
            for label, count in counts.items():
                result.append({"Column": col, "Category": str(label), "Count": int(count)})
    return result, numeric_cols, categorical_cols, date_cols

def make_unique_column_names(names):
    used = {}
    unique = []
    for name in names:
        base_name = str(name) or "column"
        count = used.get(base_name, 0) + 1
        used[base_name] = count
        unique.append(base_name if count == 1 else f"{base_name}_{count}")
    return unique

def apply_dataset_operation(slug, df):
    if slug == "fix-column-names":
        df.columns = make_unique_column_names([
            "_".join(str(c).strip().lower().split())
            for c in df.columns
        ])
    elif slug == "strip-spaces":
        df.columns = [str(c).strip() for c in df.columns]
        for col in df.select_dtypes(include=["object", "string"]).columns:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
    elif slug == "remove-special-characters":
        df.columns = make_unique_column_names([
            re.sub(r"[^0-9a-zA-Z_]+", "_", str(c)).strip("_") or "column"
            for c in df.columns
        ])
    elif slug == "remove-unwanted-columns":
        remove_cols = [
            c for c in df.columns
            if str(c).lower().startswith("unnamed") or df[c].isna().all()
        ]
        df = df.drop(columns=remove_cols)
    elif slug == "remove-duplicate-columns":
        df = df.loc[:, ~df.T.duplicated()]
    elif slug == "fix-skew-outliers":
        for col in df.select_dtypes(include=np.number).columns:
            series = pd.to_numeric(df[col], errors="coerce")
            q1, q3 = series.quantile([0.25, 0.75])
            iqr = q3 - q1
            if pd.notna(iqr) and iqr > 0:
                series = series.clip(q1 - 1.5 * iqr, q3 + 1.5 * iqr)

            # Apply log1p only when values are non-negative and strongly right-skewed.
            valid = series.dropna()
            if len(valid) > 2 and valid.min() >= 0 and valid.skew() > 1:
                series = np.log1p(series)

            df[col] = series
    elif slug == "fill-missing-values":
        for col in df.columns:
            if df[col].isna().any():
                if pd.api.types.is_numeric_dtype(df[col]):
                    median = df[col].median()
                    if pd.notna(median):
                        df[col] = df[col].fillna(median)
                else:
                    mode = df[col].mode(dropna=True)
                    if not mode.empty:
                        df[col] = df[col].fillna(mode.iloc[0])
    elif slug == "fill-relative-values":
        df = df.ffill().bfill()
    elif slug == "remove-duplicate-rows":
        df = df.drop_duplicates()
    elif slug == "categorical-encoding":
        cats = [
            col for col in df.select_dtypes(include=["object", "category", "bool"]).columns
            if df[col].nunique(dropna=True) <= 20
            and "date" not in str(col).lower()
            and "time" not in str(col).lower()
        ]
        if cats:
            df = pd.get_dummies(df, columns=cats, dtype=int)
    else:
        raise ValueError("This operation is an analysis operation and does not modify the dataset.")
    return df


def get_applicable_steps(df):
    numeric_cols = df.select_dtypes(include=np.number).columns.tolist()
    categorical_cols = df.select_dtypes(include=["object", "category", "bool"]).columns.tolist()
    missing = bool(df.isna().any().any())
    duplicate_rows = bool(df.duplicated().any())
    duplicate_columns = bool(df.T.duplicated().any())
    outliers_or_skew = False
    for col in numeric_cols:
        series = pd.to_numeric(df[col], errors="coerce").dropna()
        if len(series) > 2:
            q1, q3 = series.quantile([0.25, 0.75])
            iqr = q3 - q1
            if iqr > 0 and ((series < q1 - 1.5 * iqr) | (series > q3 + 1.5 * iqr)).any():
                outliers_or_skew = True
            if abs(float(series.skew())) > 1:
                outliers_or_skew = True
    date_cols = [
        col for col in df.columns
        if "date" in str(col).lower() or "time" in str(col).lower()
        or pd.api.types.is_datetime64_any_dtype(df[col])
    ]
    has_special = any(re.search(r"[^0-9a-zA-Z_ ]", str(c)) for c in df.columns)
    has_spaces = any(str(c) != str(c).strip() or " " in str(c) for c in df.columns)
    has_string_values = bool(categorical_cols)
    has_unwanted = any(str(c).lower().startswith("unnamed") or df[c].isna().all() for c in df.columns)
    applicable = {
        "fix-column-names": True,
        "strip-spaces": has_spaces or has_string_values,
        "remove-special-characters": has_special,
        "remove-unwanted-columns": has_unwanted,
        "remove-duplicate-columns": duplicate_columns,
        "split-data-types": bool(numeric_cols or categorical_cols or date_cols),
        "check-outliers-skewness": bool(numeric_cols),
        "fix-skew-outliers": bool(numeric_cols) and outliers_or_skew,
        "fill-missing-values": missing,
        "describe-data": not df.empty,
        "fill-relative-values": missing,
        "remove-duplicate-rows": duplicate_rows,
        "univariate-analysis": not df.empty and len(df.columns) > 0,
        "multivariate-analysis": len(numeric_cols) >= 2,
        "correlation-analysis": len(numeric_cols) >= 2,
        "find-trends": bool(date_cols and numeric_cols),
        "plots": bool(numeric_cols or categorical_cols),
        "multicollinearity": len(numeric_cols) >= 2,
        "categorical-encoding": any(
            df[col].nunique(dropna=True) <= 20
            and "date" not in str(col).lower()
            and "time" not in str(col).lower()
            for col in categorical_cols
        )
    }
    filtered_steps = []
    for step in PROCESS_STEPS:
        operations = [op for op in step["operations"] if applicable.get(op[0], False)]
        if operations:
            filtered_steps.append({**step, "display_operations": operations})
    return filtered_steps

@app.route("/learn/process")
def learn_process():
    db = SessionLocal()
    try:
        dataset = get_latest_dataset(db)
        if dataset is None:
            steps = [
                {**step, "display_operations": step["operations"]}
                for step in PROCESS_STEPS
            ]
        else:
            applicable_steps = {
                step["id"]: step
                for step in get_applicable_steps(load_dataset_dataframe(db, dataset))
            }
            # Always show all three workflow buttons. Only the operations inside
            # each step are filtered according to the latest uploaded dataset.
            steps = [
                {
                    **step,
                    "display_operations": applicable_steps.get(step["id"], {}).get("display_operations", [])
                }
                for step in PROCESS_STEPS
            ]
        return render_template("learning/process.html", process_steps=steps, dataset=dataset)
    finally:
        db.close()


@app.route("/learn/process/step/<step_id>")
def learn_process_step(step_id):
    step_definition = next((item for item in PROCESS_STEPS if item["id"] == step_id), None)
    if step_definition is None:
        return "Learning step not found", 404

    db = SessionLocal()
    try:
        dataset = get_latest_dataset(db)
        if dataset is None:
            display_operations = step_definition["operations"]
        else:
            applicable_steps = get_applicable_steps(load_dataset_dataframe(db, dataset))
            matching_step = next(
                (item for item in applicable_steps if item["id"] == step_id),
                None
            )
            display_operations = matching_step["display_operations"] if matching_step else []

        step = {**step_definition, "display_operations": display_operations}
        step_templates = {
            "preprocessing": "learning/preprocessing.html",
            "processing": "learning/processing.html",
            "eda": "learning/eda.html",
        }
        return render_template(step_templates[step_id], step=step, dataset=dataset)
    finally:
        db.close()

@app.route("/learn/process/<slug>", methods=["GET", "POST"])
def learn_process_operation(slug):
    operation = next(
        ((step, item) for step in PROCESS_STEPS for item in step["operations"] if item[0] == slug),
        None
    )
    if operation is None:
        return "Learning operation not found", 404
    step, item = operation
    db = SessionLocal()
    try:
        dataset = get_latest_dataset(db)
        if dataset is None:
            return render_template(
                "learning/operation.html",
                step=step, operation=item, dataset=None,
                result=[], numeric_cols=[], categorical_cols=[], date_cols=[],
                message=None, changed=False
            )
        df = load_dataset_dataframe(db, dataset)
        message = None
        changed = False
        if request.method == "POST":
            if slug in {"fix-column-names", "strip-spaces", "remove-special-characters",
                        "remove-unwanted-columns", "remove-duplicate-columns",
                        "fix-skew-outliers", "fill-missing-values",
                        "fill-relative-values", "remove-duplicate-rows",
                        "categorical-encoding"}:
                before_rows, before_cols = len(df), len(df.columns)
                df = apply_dataset_operation(slug, df)
                save_dataset_dataframe(db, dataset, df)
                db.commit()
                message = (
                    f"Operation completed and saved to MySQL. "
                    f"Rows: {before_rows} → {len(df)}; "
                    f"Columns: {before_cols} → {len(df.columns)}."
                )
                changed = True
            else:
                message = "Analysis completed using the latest uploaded dataset."
        result, numeric_cols, categorical_cols, date_cols = operation_result(slug, df)
        chart_data = []
        if slug == "plots":
            for col in numeric_cols[:3]:
                series = pd.to_numeric(df[col], errors="coerce").dropna()
                if not series.empty:
                    bins = pd.cut(series, bins=min(8, max(2, series.nunique())), include_lowest=True)
                    counts = bins.value_counts(sort=False)
                    chart_data.append({"title": f"{col} distribution", "labels": [str(x) for x in counts.index], "values": [int(x) for x in counts.values]})
            for col in categorical_cols[:3]:
                counts = df[col].astype("string").fillna("Missing").value_counts().head(10)
                if not counts.empty:
                    chart_data.append({"title": f"{col} category counts", "labels": [str(x) for x in counts.index], "values": [int(x) for x in counts.values]})
        preview = df.head(10).astype(object).where(pd.notna(df.head(10)), None).to_dict(orient="records")
        return render_template(
            "learning/operation.html",
            step=step, operation=item, dataset=dataset,
            result=result, numeric_cols=numeric_cols,
            categorical_cols=categorical_cols, date_cols=date_cols,
            message=message, changed=changed, preview=preview, chart_data=chart_data,
            row_count=len(df), column_count=len(df.columns),
            missing_count=int(df.isna().sum().sum())
        )
    except Exception as exc:
        db.rollback()
        app.logger.exception("Learning operation failed")
        flash(f"Operation failed: {exc}", "danger")
        return redirect(url_for("learn_process_operation", slug=slug))
    finally:
        db.close()


@app.route("/learn/validation")
def learn_validation():
    return render_template("learning/validation.html")


@app.route("/learn/pandas")
def learn_pandas():
    return render_template("learning/pandas.html")


@app.route("/learn/mysql")
def learn_mysql():
    return render_template("learning/mysql.html")


@app.route("/learn/errors")
def learn_errors():
    return render_template("learning/errors.html")


@app.route("/learn/testing")
def learn_testing():
    return render_template("learning/testing.html")


# -----------------------------
# 12. Run Application
# -----------------------------

if __name__ == "__main__":

    app.run(
        debug=True,
        host="127.0.0.1",
        port=5000
    )
