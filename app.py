import json
import os

import pandas as pd
import streamlit as st

st.set_page_config(page_title="GreenSpec AI", page_icon="🌱")

# ---------------------------------------------------------------
# Data source
# To read straight from your Google Sheet: in Sheets go to
# File > Share > Publish to web > choose the sheet > CSV, then paste
# the link below. Leave it empty to use materials.csv in this folder.
# The sheet must keep the same 4 columns in the same order.
# ---------------------------------------------------------------
SHEET_CSV_URL = ""

# Countries the product can be sold in (must match the Country column in regulations.csv)
COUNTRIES = ["EU", "US", "UAE"]

# How the product can be made (shown in the results; does not change the score)
MANUFACTURING = [
    "Moulding (plastic, rubber, glass)",
    "Metal forming (casting, rolling, stamping)",
    "Firing, mixing or curing (brick, ceramic, concrete, asphalt, gypsum)",
    "Weaving and sewing (fabrics)",
    "Cutting and assembly (wood, cardboard)",
]

# Extra context shown above the laws for a country (optional)
COUNTRY_NOTES = {
    "US": "The US has no federal climate (carbon) laws right now: it left the Paris Agreement "
          "in January 2026, and in February 2026 the EPA stopped regulating greenhouse gases. "
          "Federal waste, pollution, chemical and safety laws still apply, and some states "
          "(such as California) have their own climate rules. These are listed below.",
}

# How much each factor counts towards the final score (adds up to 1)
WEIGHTS = {"carbon": 0.4, "recycling": 0.3, "energy": 0.3}

# AI for step 4: Google Gemini (free tier), using GEMINI_API_KEY from Streamlit Secrets.
# With no key, or if the AI fails, it shows the backup in suggestions.csv.
GEMINI_MODELS = ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-flash-latest"]  # tried in order


@st.cache_data
def load_materials():
    df = pd.read_csv(SHEET_CSV_URL or "materials.csv")
    df.columns = ["material", "carbon", "recycling", "energy"]
    df["material"] = df["material"].str.strip()
    return df.set_index("material")


@st.cache_data
def load_regulations():
    # Step 5: laws per country and material. BBA team: edit regulations.csv
    # to add or change laws - no code changes needed.
    df = pd.read_csv("regulations.csv")
    df.columns = ["country", "material", "regulation", "covers"]
    return df.apply(lambda col: col.str.strip())


@st.cache_data
def load_backup_suggestions():
    # Shown when no AI key is set or the AI is unavailable
    df = pd.read_csv("suggestions.csv")
    df.columns = ["material", "alternative", "why", "trade_off"]
    return df.apply(lambda col: col.str.strip())


def sustainability_score(carbon, recycling, energy):
    """Return a score from 1 to 10 where higher means greener.

    In the sheet, a HIGH carbon or energy number is BAD, so those two are
    flipped (11 - value) first. Recycling is already "higher is better".
    """
    parts = {
        "Low carbon": 11 - carbon,
        "Recyclability": recycling,
        "Low energy": 11 - energy,
    }
    total = (
        parts["Low carbon"] * WEIGHTS["carbon"]
        + parts["Recyclability"] * WEIGHTS["recycling"]
        + parts["Low energy"] * WEIGHTS["energy"]
    )
    return round(total, 1), parts


# ---------------------------------------------------------------
# Step 4: AI suggestions
# ---------------------------------------------------------------
def get_secret(name):
    """Read a key from Streamlit Secrets, or from an environment variable."""
    try:
        return st.secrets[name]
    except Exception:
        return os.environ.get(name)


def better_materials(material, score, materials_df):
    """Materials in our sheet that score higher than the current one, best first."""
    scores = {
        name: sustainability_score(r.carbon, r.recycling, r.energy)[0]
        for name, r in materials_df.iterrows()
    }
    better = {name: s for name, s in scores.items() if name != material and s > score}
    return dict(sorted(better.items(), key=lambda kv: kv[1], reverse=True))


def build_prompt(product, material, manufacturing, country, score, better):
    # Engineering team: if the AI's answers are not realistic, improve the
    # wording of this question (see step 4 in the project plan).
    options = "\n".join(f"- {name} (score {s}/10)" for name, s in better.items())
    return f"""You are a sustainability advisor helping a product team.

Product: {product}
Current material: {material} (our sustainability score: {score}/10)
How it is manufactured: {manufacturing}
Market it is sold in: {country}

Choose up to two replacement materials for this product. You may ONLY choose from this list of materials in our database, all of which score higher than {material}:
{options}

Rules:
- Use the material names exactly as written in the list. Never suggest anything that is not in the list.
- Pick the materials that would most realistically work for this product and still let it do its job.
- Consider how it is manufactured, and say if the process would need to change.
- Write in plain English for a non-expert.

Reply with JSON only, in exactly this shape:
{{"suggestions": [{{"material": "<name from the list>", "why": "<why it is greener and how it would work for this product, 1-2 sentences>", "trade_off": "<the main trade-off, 1 sentence>"}}]}}"""


def parse_ai_suggestions(text, better):
    """Read the AI's JSON answer and keep only materials from our list."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    items = json.loads(text).get("suggestions", [])
    valid = [s for s in items if isinstance(s, dict) and s.get("material") in better]
    return valid[:2]


def show_suggestion(i, name, why, trade_off, material, score, materials_df):
    alt = materials_df.loc[name]
    alt_score, _ = sustainability_score(alt["carbon"], alt["recycling"], alt["energy"])
    with st.container(border=True):
        st.markdown(f"**{i}. {name}**")
        st.caption(f"Score: {alt_score} / 10 ({round(alt_score - score, 1):+} vs {material})")
        st.write(why)
        st.write(f"**Trade-off:** {trade_off}")


# Cached, so submitting the same product twice does not use up another request
@st.cache_data(show_spinner=False, ttl=3600)
def ask_gemini(prompt):
    from google import genai

    client = genai.Client(api_key=get_secret("GEMINI_API_KEY"))
    last_error = None
    for model in GEMINI_MODELS:
        try:
            response = client.models.generate_content(
                model=model, contents=prompt,
                config={"response_mime_type": "application/json"},
            )
            return response.text, model
        except Exception as e:  # e.g. model name retired: try the next one
            last_error = e
    raise last_error


def show_backup_suggestions(material, score, materials_df, better):
    try:
        options = load_backup_suggestions()
    except FileNotFoundError:
        st.info("Saved suggestions aren't available: suggestions.csv is missing from the app folder.")
        return
    options = options[(options["material"] == material) & (options["alternative"].isin(better.keys()))]
    if options.empty:
        st.info("No saved suggestions for this material yet. Materials in our database that score higher: "
                + ", ".join(f"{n} ({s})" for n, s in list(better.items())[:3]))
    for i, opt in enumerate(options.itertuples(), start=1):
        show_suggestion(i, opt.alternative, opt.why, opt.trade_off, material, score, materials_df)


materials = load_materials()
regulations = load_regulations()

st.title("🌱 GreenSpec AI")
st.write("Enter your product details to check how sustainable it is.")

with st.form("product_form"):
    product_name = st.text_input("Product name", placeholder="e.g. Water bottle")
    material = st.selectbox("Material it is made from", materials.index.tolist(),
                            index=None, placeholder="Choose a material")
    manufacturing = st.selectbox("How it is manufactured", MANUFACTURING,
                                 index=None, placeholder="Choose how it is made")
    country = st.selectbox("Country it is sold in", COUNTRIES,
                           index=None, placeholder="Choose where it is sold")

    submitted = st.form_submit_button("Submit")

if submitted:
    if not all([product_name.strip(), material, manufacturing, country]):
        st.error("Please fill in all four fields.")
    else:
        row = materials.loc[material]
        score, parts = sustainability_score(row["carbon"], row["recycling"], row["energy"])

        # Saved so later steps can use it
        st.session_state["product"] = {
            "name": product_name.strip(),
            "material": material,
            "manufacturing": manufacturing,
            "country": country,
            "score": score,
        }

        st.subheader(f"Results for {product_name.strip()}")
        st.write(f"**Material:** {material} · **Made by:** {manufacturing} · **Sold in:** {country}")

        if score >= 7:
            label = "🟢 Good"
        elif score >= 4.5:
            label = "🟡 Average"
        else:
            label = "🔴 Poor"
        st.metric("Sustainability score", f"{score} / 10", label, delta_color="off")

        st.write("**Score breakdown** (higher is better for all three)")
        chart = pd.DataFrame({"Score (1-10)": parts})
        st.bar_chart(chart)

        # --- Step 4: AI suggestions (only materials from our database) ---
        st.subheader(f"🤖 Greener replacements for {material}")
        better = better_materials(material, score, materials)

        if not better:
            st.success(f"{material} already has the highest score in our database, "
                       "so there is no greener replacement to suggest.")
        else:
            ai_on = bool(get_secret("GEMINI_API_KEY"))
            suggestions = []
            if ai_on:
                prompt = build_prompt(product_name.strip(), material, manufacturing,
                                      country, score, better)
                try:
                    with st.spinner("Asking Gemini for greener materials..."):
                        answer, model_used = ask_gemini(prompt)
                    suggestions = parse_ai_suggestions(answer, better)
                    if not suggestions:
                        st.warning("Gemini didn't suggest any materials from our database, "
                                   "so here are our saved suggestions instead.")
                except ImportError:
                    st.warning("The Gemini package isn't installed on the server. Check requirements.txt "
                               "is uploaded, then reboot the app. Showing saved suggestions instead.")
                except Exception as e:
                    st.warning(f"Gemini could not answer right now ({e.__class__.__name__}), "
                               "so here are our saved suggestions instead.")

            if suggestions:
                for i, s in enumerate(suggestions, start=1):
                    show_suggestion(i, s["material"], s.get("why", ""), s.get("trade_off", ""),
                                    material, score, materials)
                st.caption(f"Suggested by Gemini AI ({model_used}), chosen from our materials database.")
            else:
                if not ai_on:
                    st.caption("No AI key set up yet, so showing our saved suggestions.")
                show_backup_suggestions(material, score, materials, better)

        # --- Step 5: Regulations panel ---
        st.subheader(f"📜 Rules for {material} in the {country}")
        if country in COUNTRY_NOTES:
            st.info(COUNTRY_NOTES[country], icon="ℹ️")
        laws = regulations[(regulations["country"] == country) & (regulations["material"] == material)]
        if laws.empty:
            st.info(f"Regulations for {material} in the {country} haven't been added yet.")
        else:
            with st.container(border=True):
                for law in laws.itertuples():
                    st.markdown(f"- **{law.regulation}**: {law.covers}")
            st.caption("Some rules cover several materials, and whether they apply can depend on "
                       "the product, the industry and legal thresholds. This is a summary, not legal advice.")
