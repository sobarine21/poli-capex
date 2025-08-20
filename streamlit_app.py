import streamlit as st
import pandas as pd
import numpy as np
import io
import re

# --- Page Configuration ---
st.set_page_config(page_title="Political Cap-Ex Index Generator", layout="wide")
st.title("🏛️ Political Cap-Ex Index Generator")

st.markdown("""
This tool calculates a **Political Cap-Ex Index** for each listed company, based on their donations (direct or via electoral bonds) to political parties. 
It ensures **no duplicate companies** appear in the output and provides advanced controls for a transparent, comparable analysis.
""")

# --- Helper Functions ---

def load_file(uploaded_file):
    """Loads an uploaded file (CSV or Excel) into a pandas DataFrame."""
    if uploaded_file is None:
        return None
    try:
        return pd.read_csv(uploaded_file) if uploaded_file.name.lower().endswith('.csv') else pd.read_excel(uploaded_file)
    except Exception as e:
        st.error(f"Error loading {getattr(uploaded_file, 'name', 'file')}: {e}")
        return None

def find_company_column(df):
    """Finds the first column in a DataFrame that contains 'COMPANY' in its name."""
    return next((col for col in df.columns if "COMPANY" in str(col).upper()), None)

def to_numeric_safe(series):
    """Converts a pandas Series to numeric, handling INR notations like Rs. x,xx,xxx."""
    def parse_amount(v):
        if pd.isnull(v):
            return 0
        s = str(v)
        # Remove commas and Rs. and any non-digit/decimal
        s = s.upper().replace("RS.", "").replace(",", "").replace(" ", "")
        s = s.replace("LACS+", "00000").replace("LACS", "00000") # crude but works for most
        s = s.replace("THOU+", "000").replace("THOU", "000")
        s = s.replace("CR+", "0000000").replace("CR", "0000000")
        # Try to extract the numeric part
        num = re.findall(r"[\d.]+", s)
        try:
            return float(num[0]) if num else 0
        except Exception:
            return 0
    return pd.Series([parse_amount(x) for x in series], index=series.index)

def clean_and_standardize_headers(df):
    """Standardizes DataFrame column headers to uppercase and strips whitespace."""
    df.columns = [str(c).strip().upper() for c in df.columns]
    return df

def normalize_data(df, columns, method='Min-Max Scaling'):
    """Applies the selected normalization method to the specified columns."""
    normalized_df = pd.DataFrame(index=df.index)
    for col in columns:
        series = df[col].astype(float)
        if method == 'Min-Max Scaling':
            if series.max() == series.min():
                normalized_df[f"scaled_{col}"] = 0.0
            else:
                normalized_df[f"scaled_{col}"] = (series - series.min()) / (series.max() - series.min())
        elif method == 'Z-Score Standardization':
            std = series.std()
            if std == 0:
                normalized_df[f"scaled_{col}"] = 0.0
            else:
                normalized_df[f"scaled_{col}"] = (series - series.mean()) / std
        else:
            normalized_df[f"scaled_{col}"] = series  # fallback (shouldn't happen)
    return normalized_df

def fuzzy_match_company(donor, company_names):
    """Attempts to match a donor against a list of company names using loose matching."""
    donor_str = str(donor).upper().strip()
    for comp in company_names:
        comp_str = str(comp).upper().strip()
        # Exact or substring match
        if donor_str == comp_str or donor_str in comp_str or comp_str in donor_str:
            return comp
        # Remove PRIVATE LIMITED/LTD/INC/CO. for matching
        donor_slim = re.sub(r'\b(PVT\.?|PRIVATE)?\s*LTD\.?|LIMITED|INC\.?|CO\.?', '', donor_str)
        comp_slim = re.sub(r'\b(PVT\.?|PRIVATE)?\s*LTD\.?|LIMITED|INC\.?|CO\.?', '', comp_str)
        if donor_slim.strip() and comp_slim.strip() and (donor_slim.strip() == comp_slim.strip()):
            return comp
    return None

# --- Sidebar for Advanced Settings ---
st.sidebar.header("⚙️ Advanced Settings")
normalization_method = st.sidebar.radio(
    "1. Normalization Method",
    ["Min-Max Scaling", "Z-Score Standardization"],
    help="**Min-Max:** Scales values to a [0, 1] range. **Z-Score:** Standardizes values based on mean and std."
)
bonus_logic = st.sidebar.radio(
    "2. Index Polarity",
    ["Penalize Donations (Lower Score)", "Reward Donations (Higher Score)"],
    help="Choose whether high political capex should lower (penalty) or increase (bonus) the index."
)

# --- 1. File Uploads ---
st.header("1. Upload Files")
col1, col2, col3 = st.columns(3)
constituents_file = col1.file_uploader("Upload Constituents File", type=["xlsx", "xls", "csv"])
political_donors_file = col2.file_uploader("Upload Indian Political Donors File", type=["xlsx", "xls", "csv"])
electoral_bonds_file = col3.file_uploader("Upload Electoral Bond Holders File", type=["xlsx", "xls", "csv"])

# --- Data Loading and Preprocessing ---
df_const = load_file(constituents_file)
df_pol = load_file(political_donors_file)
df_bonds = load_file(electoral_bonds_file)

company_names = []
if df_const is not None:
    df_const = clean_and_standardize_headers(df_const)
    company_col_const = find_company_column(df_const)
    if company_col_const:
        df_const.rename(columns={company_col_const: "COMPANY"}, inplace=True)
    if "COMPANY" in df_const.columns:
        df_const["COMPANY"] = df_const["COMPANY"].astype(str).str.upper().str.strip()
        company_names = list(df_const["COMPANY"].unique())

# --- Extract/Prepare Donor Data ---

# 1. Direct Political Donors
direct_donations = {}
if df_pol is not None:
    df_pol = clean_and_standardize_headers(df_pol)
    # Try to match each donor to a company constituent
    if "DONOR" in df_pol.columns and company_names:
        for i, row in df_pol.iterrows():
            matched = fuzzy_match_company(row["DONOR"], company_names)
            if matched:
                amt = to_numeric_safe(pd.Series([row.get("AMOUNT", 0)])).iloc[0]
                direct_donations[matched] = direct_donations.get(matched, 0) + amt

# 2. Electoral Bond Donors
bond_donations = {}
if df_bonds is not None:
    df_bonds = clean_and_standardize_headers(df_bonds)
    if "DONOR" in df_bonds.columns and company_names:
        for i, row in df_bonds.iterrows():
            matched = fuzzy_match_company(row["DONOR"], company_names)
            if matched:
                amt = to_numeric_safe(pd.Series([row.get("AMOUNT", 0)])).iloc[0]
                bond_donations[matched] = bond_donations.get(matched, 0) + amt

# --- Main Calculation Logic ---
st.markdown("---")
if df_const is not None:
    st.header("2. Configure Metric Weights")

    wcols = st.columns(3)
    w_direct = wcols[0].slider("Direct Political Donations (Weight)", 0.0, 1.0, 0.60, 0.05)
    w_bond = wcols[1].slider("Electoral Bond Purchases (Weight)", 0.0, 1.0, 0.40, 0.05)
    w_total = wcols[2].slider("Total Cap-Ex (Visibility)", 0.0, 1.0, 0.0, 0.05, help="Include total capex as a factor if desired.")

    st.markdown("---")
    st.header("3. Generate Political Cap-Ex Index")

    if st.button("Calculate Index", type="primary", use_container_width=True):
        with st.spinner("Processing data..."):
            merged = df_const.copy()
            # Add donation columns
            merged["DIRECT_DONATION"] = merged["COMPANY"].map(direct_donations).fillna(0)
            merged["ELECTORAL_BOND"] = merged["COMPANY"].map(bond_donations).fillna(0)
            merged["TOTAL_POLITICAL_CAPEX"] = merged["DIRECT_DONATION"] + merged["ELECTORAL_BOND"]

            # Normalize
            metrics_to_normalize = ["DIRECT_DONATION", "ELECTORAL_BOND"]
            if w_total > 0:
                metrics_to_normalize.append("TOTAL_POLITICAL_CAPEX")

            scaled_metrics = normalize_data(merged, metrics_to_normalize, normalization_method)

            # Index calculation (by polarity)
            if bonus_logic == "Penalize Donations (Lower Score)":
                score = 100.0
                score -= w_direct * scaled_metrics.get("scaled_DIRECT_DONATION", 0)
                score -= w_bond * scaled_metrics.get("scaled_ELECTORAL_BOND", 0)
                score -= w_total * scaled_metrics.get("scaled_TOTAL_POLITICAL_CAPEX", 0)
            else:
                score = 0.0
                score += w_direct * scaled_metrics.get("scaled_DIRECT_DONATION", 0)
                score += w_bond * scaled_metrics.get("scaled_ELECTORAL_BOND", 0)
                score += w_total * scaled_metrics.get("scaled_TOTAL_POLITICAL_CAPEX", 0)

            index_col = "POLITICAL_CAPEX_INDEX"
            merged[index_col] = score
            if normalization_method == 'Min-Max Scaling':
                if bonus_logic == "Penalize Donations (Lower Score)":
                    merged[index_col] = merged[index_col].clip(lower=0, upper=100)
                else:
                    merged[index_col] = merged[index_col].clip(lower=0, upper=1)  # bonus mode is 0-1

            merged["RANK"] = merged[index_col].rank(method='min', ascending=(bonus_logic=="Reward Donations (Higher Score)")).astype(int)

            # --- Display
            st.success("✅ Calculation complete! Each company is now listed only once.")
            display_cols = [
                "RANK", "COMPANY", index_col,
                "INDUSTRY", "SYMBOL", "SERIES", "ISIN",
                "DIRECT_DONATION", "ELECTORAL_BOND", "TOTAL_POLITICAL_CAPEX"
            ]
            result_df = merged[[c for c in display_cols if c in merged.columns]] \
                .sort_values("RANK") \
                .reset_index(drop=True)

            st.dataframe(result_df, use_container_width=True, height=600)

            # Download Options
            excel_buffer = io.BytesIO()
            with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
                result_df.to_excel(writer, index=False, sheet_name="Political Capex Index")
            excel_bytes = excel_buffer.getvalue()
            csv_bytes = result_df.to_csv(index=False).encode("utf-8")

            d_col1, d_col2 = st.columns(2)
            d_col1.download_button("📥 Download as Excel", data=excel_bytes, file_name="political_capex_index.xlsx")
            d_col2.download_button("📄 Download as CSV", data=csv_bytes, file_name="political_capex_index.csv")

else:
    st.info("👋 Welcome! Please upload your Constituents file to begin.")
