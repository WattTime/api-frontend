"""Entry point: route between the data page and the simulated sign-in screens."""
import streamlit as st

import routes

st.set_page_config(page_title="WattTime Historical Data Download", page_icon=":material/bolt:", layout="wide")

# Date picker: months spanning 6 calendar weeks make the popup 32 px taller than
# 5-week months. When the popup opens above its field, that moves its top edge and
# the month arrows, so clicking "next" repeatedly misses. Reserve 6 rows always.
# Also hide the picker's built-in "Date range" presets: they always end today, and
# the page offers its own quick ranges that end before the newest, unpublished data.
st.markdown(
    "<style>[data-testid='stDateInputCalendar'] [role='application'] { min-height: 259px; }"
    "[data-testid='stDateInputQuickSelect'] { display: none; }</style>",
    unsafe_allow_html=True,
)

st.navigation(routes.all_pages(), position="hidden").run()
