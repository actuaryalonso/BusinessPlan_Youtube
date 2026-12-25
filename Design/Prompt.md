# Target
Build a reinsurer business plan model: 

1. MySQL as the database, 
2. Python as the calculation engine, 
3. Streamlit as the front end.

## Architecture
ODS (MySQL inputs) → Python engine (calculation) → DWD (MySQL outputs) → ADS views (front end data support) → Streamlit

## Database

Database demo_youtube is ready. 
Connection info lives in .env — keep it out of git.

### Naming
1. ods_ for raw inputs, Operational Data Store 
2. dwd_ for outputs, Data Warehouse Detail
3. ads_ for views built based on dwd to support the front end. Application Data Store 

### Input tables:

ods_lob — all lines of business

ods_data_nb — EPI, LR, AcqR for LOB ABAA

ods_pattern
1. Written Pattern (ignore for now), 
2. Earned Pattern (applied to EPI to get Earned Premium)
3. Payment Pattern (ignore for now)

## Calculations

### Python engine set up 
1. lob.py defines the LOB class with the calculation steps ;
2. main.py loops calculatios over each LOB;  
3. app.py is the front-end shell with one .py per page; 

### Formulas:

#### UY basis
0. EPI, which is the input, ultimate premium.
1. UL = EPI × LR, ultiamte loss.
2. UAC = EPI × AcqR, ultimate acquistion cost.
3. UY Profit = EPI - UL - UAC

#### FY basis
1. GEP = EPI × Earned Pattern, gross earned premium.
2. GIL = GEP × LR, gorss incurred loss.
3. GEC = GEP × AcqR, gross earned commission/acquistion cost amortised
4. FY Profit = GEP - GIL - GEC

Ignore retro recoveries, ULAE, discounting, risk margin, written premium, claim payments.

## Front End

### Sidebar filters
multi-select for Region, LOB, TYPE, NATURE. Empty = All.

### Batch selection (Batch A old / Batch B new) 
appears only on comparison pages (2, 4, 5), at the top of the page — not in the sidebar.

### Page 1 — Batch Administration
1. create a batch (copy from existing), with valuation quarter, and round info. e.g. 2026Q4 R1
2. delete a batch, 
3. summary table of existing batches.

### Page 2 — Business Plan 
1. batch selection; 
2. assumption update for Batch B (EPI, LR, AcqR); 
3. comparison table for EPI, LR, AcqR ordered Batch A, Batch B, Delta (B−A), with UY row index.

### Page 3 — Data Management
1. download template,
2. upload inputs, 
3. run calculation, 
4. run log.

### Page 4 — Underwriting Year
1. batch selection; 
2. UY-basis results (EPI, EAC, UL, UY Profit) with UY column index for Batch B
3. batch comparison for selected UY.

### Page 5 — Financial Year
1. batch selection; 
2. FY-basis results (GEP, GEC, GIL, FY Profit) with FY column index for Batch B 
3. batch comparison for selected FY, plus a UY filter to see the source of FY profit by UY.

## Others

Working directory: C:\Users\actuaryalonso\Desktop\BusinessPlan_Youtube.

Use the .venv at C:\Users\actuaryalonso\Desktop\BusinessPlan\.venv.

Don't refer other files in C:\Users\actuaryalonso\Desktop\BusinessPlan.

Don't refer C:\Users\actuaryalonso\Desktop\BusinessPlan_Youtube\Design\711 Re Business Plan Demo.xlsx

Ignore the git history, don't refer to the code committed previously.

Document the technical design in a .md file.

As this is a simple demo, please do the tests at a later stage.