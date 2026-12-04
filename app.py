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

# AI models for step 4. The app uses whichever key is set in Streamlit Secrets:
#   GEMINI_API_KEY    -> Google Gemini (free tier)
#   ANTHROPIC_API_KEY -> Claude (paid; used instead of Gemini if both are set)
# With no key, or if the AI fails, it shows the backup in suggestions.csv.
CLAUDE_MODEL = "claude-haiku-5-5"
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


def build_prompt(product, material, manufacturing, country, score, materials_df):
    # Engineering team: if the AI's answers are not realistic, improve the
    # wording of this question (see step 4 in the project plan).
    table = "\n".join(
        f"- {name}: carbon {r.carbon}, recycling {r.recycling}, energy {r.energy}, "
        f"score {sustainability_score(r.carbon, r.recycling, r.energy)[0]}/10"
        for name, r in materials_df.iterrows()
    )
    return f"""You are a sustainability advisor helping a product team.

Product: {product}
Current material: {material} (our sustainability score: {score}/10)
How it is manufactured: {manufacturing}
Market it is sold in: {country}

This product uses {material}. Suggest two greener alternative materials that could replace it, and explain why, in plain English for a non-expert.

Rules:
- Only suggest materials that would realistically work for this product and still let it do its job.
- Consider how it is manufactured, and say if the process would need to change.
- Prefer materials from our database below when they fit, and quote their score. You may suggest a material outside the list if nothing in it fits, but say it is not in our database.
- Mention any trade-off (cost, strength, weight, change to the manufacturing process).

Our materials database (carbon and energy: higher is worse; recycling: higher is better):
{table}

Answer in exactly this format and keep it under 150 words:
**1. <material>** - why it is greener (1-2 sentences). Trade-off: (1 sentence).
**2. <material>** - why it is greener (1-2 sentences). Trade-off: (1 sentence)."""


# Cached, so submitting the same product twice does not use up another request
@st.cache_data(show_spinner=False, ttl=3600)
def ask_claude(prompt):
    import anthropic

    client = anthropic.Anthropic(api_key=get_secret("ANTHROPIC_API_KEY"))
    message = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=600,
        messages=[{"role": "user", "content": prompt}],
    )
    return "".join(block.text for block in message.content if block.type == "text")


@st.cache_data(show_spinner=False, ttl=3600)
def ask_gemini(prompt):
    from google import genai

    client = genai.Client(api_key=get_secret("GEMINI_API_KEY"))
    last_error = None
    for model in GEMINI_MODELS:
        try:
            return client.models.generate_content(model=model, contents=prompt).text
        except Exception as e:  # e.g. model name retired: try the next one
            last_error = e
    raise last_error


def show_backup_suggestions(material, score, materials_df):
    try:
        options = load_backup_suggestions()
    except FileNotFoundError:
        st.info("Saved suggestions aren't available: suggestions.csv is missing from the app folder.")
        return
    options = options[options["material"] == material]
    if options.empty:
        st.info("No suggestions have been added for this material yet.")
    for i, opt in enumerate(options.itertuples(), start=1):
        with st.container(border=True):
            st.markdown(f"**{i}. {opt.alternative}**")
            if opt.alternative in materials_df.index:
                alt = materials_df.loc[opt.alternative]
                alt_score, _ = sustainability_score(alt["carbon"], alt["recycling"], alt["energy"])
                st.caption(f"Score: {alt_score} / 10 ({round(alt_score - score, 1):+} vs {material})")
            else:
                st.caption("Not in our materials sheet, so no score")
            st.write(opt.why)
            st.write(f"**Trade-off:** {opt.trade_off}")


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

        # --- Step 4: AI suggestions ---
        st.subheader(f"🤖 Greener replacements for {material}")

        if get_secret("ANTHROPIC_API_KEY"):
            ai_name, ask_ai = "Claude", ask_claude
        elif get_secret("GEMINI_API_KEY"):
            ai_name, ask_ai = "Gemini", ask_gemini
        else:
            ai_name, ask_ai = None, None

        answer = None
        if ask_ai:
            prompt = build_prompt(product_name.strip(), material, manufacturing,
                                  country, score, materials)
            try:
                with st.spinner(f"Asking {ai_name} for greener materials..."):
                    answer = ask_ai(prompt)
            except ImportError:
                st.warning(f"The {ai_name} package isn't installed on the server. Check requirements.txt "
                           "is uploaded, then reboot the app. Showing saved suggestions instead.")
            except Exception as e:
                st.warning(f"{ai_name} could not answer right now ({e.__class__.__name__}), "
                           "so here are our saved suggestions instead.")

        if answer:
            st.markdown(answer)
            st.caption(f"Suggested by {ai_name} AI.")
        else:
            if not ask_ai:
                st.caption("No AI key set up yet, so showing our saved suggestions.")
            show_backup_suggestions(material, score, materials)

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
