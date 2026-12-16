"""
Boru Hattı Olay Analiz Ajanı (v0.1)
====================================
CER (Canada Energy Regulator) boru hattı olay verisini okur, analiz eder,
her olaya risk puanı verir ve bir yönetici raporu üretir.

Ajan mimarisi (araç tabanlı):
  1. veri_yukle()          -> CSV'yi okur, temizler, şirket adlarını birleştirir
  2. trend_analizi()       -> yıllara göre olay / önemli olay / yırtılma sayıları
  3. kok_neden_analizi()   -> "ne oldu" ve "neden oldu" kategorileri
  4. risk_puanla()         -> her olaya şeffaf, kural tabanlı 0-100 risk puanı
  5. denetim_boslugu()     -> son denetim ile olay arasındaki süre
  6. rapor_yaz()           -> Markdown rapor + JSON özet + riskli olay CSV'si
  7. (opsiyonel) llm_yorum() -> ANTHROPIC_API_KEY varsa Claude'a yönetici yorumu yazdırır

Kullanım:
  python boru_hatti_ajani.py veri.csv --cikti cikti/
  python boru_hatti_ajani.py veri.csv --cikti cikti/ --llm   (API anahtarı gerekir)

Not: Risk puanı karar desteği içindir; son değerlendirme her zaman
yetkili bir boru hattı bütünlüğü mühendisine aittir.
"""

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

# ----------------------------------------------------------------------------
# 1) Veri yükleme ve temizleme
# ----------------------------------------------------------------------------
SIRKET_BIRLESTIR = {
    "NGTL GP Ltd., as general partner on behalf of NGTL Limited Partnership": "NOVA Gas Transmission (NGTL)",
    "NOVA Gas Transmission Ltd.": "NOVA Gas Transmission (NGTL)",
    "Westcoast Energy Inc., carrying on business as Spectra Energy Transmission": "Westcoast Energy (Spectra)",
    "Westcoast Energy Inc.": "Westcoast Energy (Spectra)",
    "Twin Rivers Paper Company Inc.": "Twin Rivers",
    "Twin Rivers Pulp Ltd.": "Twin Rivers",
}

HIDROKARBON_GAZ = ("Natural Gas", "Propane", "Butane", "Natural Gas Liquids", "Mixed HVP")
HIDROKARBON_SIVI = ("Crude Oil", "Condensate", "Diesel", "Gasoline", "Refined")


def veri_yukle(yol: str) -> pd.DataFrame:
    try:
        df = pd.read_csv(yol, encoding="utf-8", low_memory=False)
    except UnicodeDecodeError:
        df = pd.read_csv(yol, encoding="latin-1", low_memory=False)

    df["Sirket"] = df["Company"].replace(SIRKET_BIRLESTIR)
    df["Hacim_m3"] = pd.to_numeric(df["Approximate Volume Released (m3)"], errors="coerce")
    df["Olum"] = pd.to_numeric(df["Number of fatalities"], errors="coerce").fillna(0)
    df["Yarali"] = pd.to_numeric(df["Number of individuals injured"], errors="coerce").fillna(0)
    df["Tahliye"] = pd.to_numeric(df["Number of people evacuated"], errors="coerce").fillna(0)

    # "2012/07/31 02:00:00 PM Eastern" -> tarih
    tarih = df["Occurrence Date and Time"].fillna(df["Discovered Date and Time"])
    df["Olay_Tarihi"] = pd.to_datetime(
        tarih.astype(str).str.extract(r"(\d{4}/\d{2}/\d{2})")[0], format="%Y/%m/%d", errors="coerce"
    )
    df["Son_Denetim"] = pd.to_datetime(
        df["Most recent inspection date for the failed equipment or component"], errors="coerce"
    )

    sub = df["Substance"].fillna("")
    df["Madde_Grubu"] = np.select(
        [sub.str.contains("Sour"), sub.str.startswith(HIDROKARBON_GAZ), sub.str.startswith(HIDROKARBON_SIVI)],
        ["Ekşi gaz (H2S)", "Gaz/LPG", "Sıvı hidrokarbon"],
        default="Diğer / yok",
    )
    df["Korozyon"] = df["What happened category"].fillna("").str.contains("Corrosion")
    return df


# ----------------------------------------------------------------------------
# 2) Trend analizi
# ----------------------------------------------------------------------------
def trend_analizi(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("Year")
    t = pd.DataFrame({
        "olay": g.size(),
        "onemli": g["Significant"].apply(lambda s: (s == "Yes").sum()),
        "yirtilma": g["Rupture"].apply(lambda s: (s == "Yes").sum()),
        "yangin_patlama": g["Incident Types"].apply(lambda s: s.fillna("").str.contains("Fire|Explosion").sum()),
    })
    return t


# ----------------------------------------------------------------------------
# 3) Kök neden analizi (çoklu kategorileri ayrıştırır)
# ----------------------------------------------------------------------------
def _patlat(seri: pd.Series) -> pd.Series:
    return seri.dropna().str.split(r",\s*").explode().str.strip()


def kok_neden_analizi(df: pd.DataFrame) -> dict:
    ne = _patlat(df["What happened category"]).value_counts()
    neden = _patlat(df["Why it happened category"]).value_counts()
    yirt = df[df["Rupture"] == "Yes"]
    yirt_ne = _patlat(yirt["What happened category"]).value_counts()
    return {"ne_oldu": ne, "neden_oldu": neden, "yirtilma_nedenleri": yirt_ne}


# ----------------------------------------------------------------------------
# 4) Risk puanlama (şeffaf, kural tabanlı)
# ----------------------------------------------------------------------------
RISK_KURALLARI = """
  +30  Yırtılma (rupture)
  +30  Ölüm (olay başına)
  +5   Yaralı başına (en fazla +15)
  +15  CER tarafından 'önemli' olarak işaretlenmiş
  +15  Yangın veya patlama
  +10  Ekşi gaz (H2S) salımı
  +0..15 Salınan hacim (log ölçek, 10.000 m3 ve üzeri = 15)
  +10  Şirket arazisi dışına taşmış
  +10  Çevrede kalıcı etki
  +5   Tahliye yapılmış
  Toplam 100 ile sınırlı. Yüksek >= 50, Orta 25-49, Düşük < 25
"""


def risk_puanla(df: pd.DataFrame) -> pd.DataFrame:
    p = np.zeros(len(df))
    p += np.where(df["Rupture"] == "Yes", 30, 0)
    p += np.where(df["Olum"] > 0, 30, 0)
    p += np.minimum(df["Yarali"] * 5, 15)
    p += np.where(df["Significant"] == "Yes", 15, 0)
    p += np.where(df["Incident Types"].fillna("").str.contains("Fire|Explosion"), 15, 0)
    p += np.where(df["Madde_Grubu"] == "Ekşi gaz (H2S)", 10, 0)
    hacim = df["Hacim_m3"].fillna(0).clip(lower=0)
    p += np.minimum(np.log10(hacim + 1) / 4 * 15, 15)
    p += np.where(df["Off Company Property"] == "Yes", 10, 0)
    p += np.where(df["Residual effects on the environment"] == "Yes", 10, 0)
    p += np.where(df["Tahliye"] > 0, 5, 0)
    df = df.copy()
    df["Risk_Puani"] = np.minimum(p, 100).round(1)
    df["Risk_Sinifi"] = pd.cut(df["Risk_Puani"], [-1, 24.9, 49.9, 100], labels=["Düşük", "Orta", "Yüksek"])
    return df


# ----------------------------------------------------------------------------
# 5) Denetim boşluğu: son denetimden olaya kadar geçen süre
# ----------------------------------------------------------------------------
def denetim_boslugu(df: pd.DataFrame) -> dict:
    d = df.dropna(subset=["Olay_Tarihi", "Son_Denetim"]).copy()
    d["Gun"] = (d["Olay_Tarihi"] - d["Son_Denetim"]).dt.days
    d = d[d["Gun"] >= 0]
    sonuc = {
        "kayit_sayisi": int(len(d)),
        "medyan_yil": round(d["Gun"].median() / 365, 1) if len(d) else None,
        "denetim_turleri": d["Type of most recent inspection"].value_counts().to_dict(),
    }
    k = d[d["Korozyon"]]
    sonuc["korozyon_kayit"] = int(len(k))
    sonuc["korozyon_medyan_yil"] = round(k["Gun"].median() / 365, 1) if len(k) else None
    sonuc["korozyon_5yil_ustu_oran"] = round((k["Gun"] > 5 * 365).mean() * 100, 1) if len(k) else None
    return sonuc


# ----------------------------------------------------------------------------
# 6) Opsiyonel LLM yorumu (Claude)
# ----------------------------------------------------------------------------
def llm_yorum(ozet: dict) -> str | None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    try:
        import anthropic
    except ImportError:
        return None
    istemci = anthropic.Anthropic()
    mesaj = istemci.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=1200,
        messages=[{
            "role": "user",
            "content": "Sen deneyimli bir boru hattı bütünlüğü yöneticisisin. Aşağıdaki olay "
                       "istatistiklerine bakarak Türkçe, 5 maddelik bir yönetici özeti ve 3 somut "
                       "aksiyon önerisi yaz. Veride olmayan bir şey uydurma.\n\n"
                       + json.dumps(ozet, ensure_ascii=False, default=str),
        }],
    )
    return mesaj.content[0].text


# ----------------------------------------------------------------------------
# 7) Rapor
# ----------------------------------------------------------------------------
def rapor_yaz(df, trend, neden, denetim, cikti: Path, llm_metin=None) -> dict:
    cikti.mkdir(parents=True, exist_ok=True)
    gaz_yirt = df[(df["Rupture"] == "Yes") & (df["Madde_Grubu"] == "Gaz/LPG")]
    gaz_yirt_koroz = int(gaz_yirt["Korozyon"].sum())

    ozet = {
        "donem": f"{int(df['Year'].min())}-{int(df['Year'].max())}",
        "toplam_olay": int(len(df)),
        "onemli_olay": int((df["Significant"] == "Yes").sum()),
        "yirtilma": int((df["Rupture"] == "Yes").sum()),
        "olum": int(df["Olum"].sum()),
        "yarali": int(df["Yarali"].sum()),
        "risk_dagilimi": df["Risk_Sinifi"].value_counts().to_dict(),
        "gaz_yirtilma": int(len(gaz_yirt)),
        "gaz_yirtilma_korozyon": gaz_yirt_koroz,
        "en_cok_olay_sirketleri": df["Sirket"].value_counts().head(5).to_dict(),
        "ne_oldu_ilk5": neden["ne_oldu"].head(5).to_dict(),
        "neden_oldu_ilk5": neden["neden_oldu"].head(5).to_dict(),
        "yirtilma_nedenleri": neden["yirtilma_nedenleri"].to_dict(),
        "denetim": denetim,
        "trend": trend.reset_index().to_dict(orient="records"),
    }

    kolonlar = ["Incident Number", "Year", "Sirket", "Province", "Substance", "Incident Types",
                "What happened category", "Why it happened category", "Rupture", "Significant",
                "Hacim_m3", "Olum", "Yarali", "Risk_Puani", "Risk_Sinifi"]
    riskli = df.sort_values("Risk_Puani", ascending=False)[kolonlar]
    riskli.head(100).to_csv(cikti / "en_riskli_100_olay.csv", index=False, encoding="utf-8-sig")
    df.to_csv(cikti / "tum_olaylar_risk_puanli.csv", index=False, encoding="utf-8-sig")
    (cikti / "ozet.json").write_text(json.dumps(ozet, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    sat = [
        f"# Boru Hattı Olay Analizi — CER {ozet['donem']}",
        "",
        f"- Toplam olay: **{ozet['toplam_olay']}** | Önemli: **{ozet['onemli_olay']}** | "
        f"Yırtılma: **{ozet['yirtilma']}** | Ölüm: **{ozet['olum']}** | Yaralı: **{ozet['yarali']}**",
        f"- Gaz/LPG hatlarındaki {ozet['gaz_yirtilma']} yırtılmanın **{gaz_yirt_koroz}** tanesinde korozyon/çatlak var.",
        f"- Korozyon kaynaklı olaylarda son denetimden olaya medyan süre: "
        f"**{denetim['korozyon_medyan_yil']} yıl** ({denetim['korozyon_kayit']} kayıt).",
        "",
        "## Risk puanı kuralları",
        "```" + RISK_KURALLARI + "```",
        "## En riskli 10 olay",
        riskli.head(10)[["Incident Number", "Year", "Sirket", "Substance", "Risk_Puani"]].to_markdown(index=False),
    ]
    if llm_metin:
        sat += ["", "## Yönetici yorumu (Claude)", llm_metin]
    (cikti / "rapor.md").write_text("\n".join(sat), encoding="utf-8")
    return ozet


def calistir(veri: str, cikti: str, llm: bool = False) -> dict:
    df = veri_yukle(veri)
    df = risk_puanla(df)
    trend = trend_analizi(df)
    neden = kok_neden_analizi(df)
    denetim = denetim_boslugu(df)
    ozet_on = None
    llm_metin = None
    if llm:
        ozet_on = {"trend": trend.to_dict(), "denetim": denetim,
                   "neden": {k: v.head(8).to_dict() for k, v in neden.items()}}
        llm_metin = llm_yorum(ozet_on)
    return rapor_yaz(df, trend, neden, denetim, Path(cikti), llm_metin)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Boru hattı olay analiz ajanı")
    ap.add_argument("veri")
    ap.add_argument("--cikti", default="cikti")
    ap.add_argument("--llm", action="store_true", help="Claude ile yönetici yorumu ekle")
    a = ap.parse_args()
    o = calistir(a.veri, a.cikti, a.llm)
    print(json.dumps({k: o[k] for k in ["toplam_olay", "onemli_olay", "yirtilma", "risk_dagilimi"]},
                     ensure_ascii=False, default=str))
