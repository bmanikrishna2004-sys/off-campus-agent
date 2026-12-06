"""Placement Agent.  Run:  streamlit run app.py"""
import streamlit as st

st.set_page_config(page_title="Placement Agent", page_icon="🎯", layout="wide")
st.markdown("""<style>
  .block-container {padding-top: 2.8rem;}
  [data-testid="stMetricValue"] {font-size: 1.6rem;}
  .chip {display:inline-block; padding:2px 10px; margin:0 6px 6px 0; border-radius:999px;
         border:1px solid rgba(128,128,128,.35); font-size:.8rem;}
</style>""", unsafe_allow_html=True)

pages = st.navigation([
    st.Page("views/dashboard.py", title="Dashboard", icon="🎯", default=True),
    st.Page("views/settings.py", title="Settings", icon="⚙️"),
])
pages.run()
