"""
PHMSA Gaz Dağıtım Olay Ajanı (v0.1)
====================================
PHMSA'nın gaz dağıtım olay verisini (F 7100.1, 2010-günümüz, sekmeyle ayrılmış .txt) okur:
  1. neden_analizi()      -> nedene göre olay / ölüm / yaralı
  2. eski_plastik_analizi() -> 1983 öncesi ve sonrası plastik borularda boru/kaynak/ek arızası payı
                               (Aldyl A gibi eski PE boruların yavaş çatlak riski için gösterge)
  3. bildirim_suresi()    -> 'kesin tespit' ile NRC bildirimi arasındaki süre (§191.5: 1 saat)
  4. iletim_analizi()     -> iletim hatlarında yırtılma nedenleri ve ILI uygunluğu
  5. ntsb_capraz_kontrol() -> NTSB raporundaki olayı PHMSA kaydıyla eşleştirir, neden farkını gösterir

Kullanım:
  python phmsa_ajani.py incident_gas_distribution_jan2010_present.txt \
      --iletim incident_gas_transmission_gathering_jan2010_present.txt --cikti cikti/

Notlar:
  - Olay payları, kilometre başına olay oranı değildir (boru uzunluğu verisi bu dosyada yok).
  - Bildirim süresi analizi bir uyum taramasıdır; tek başına ihlal kanıtı değildir.
"""

import argparse
import json
from pathlib import Path

import pandas as pd

NEDEN_TR = {
    "EXCAVATION DAMAGE": "Kazı hasarı",
    "OTHER OUTSIDE FORCE DAMAGE": "Diğer dış kuvvet",
    "OTHER INCIDENT CAUSE": "Diğer / bilinmeyen",
    "NATURAL FORCE DAMAGE": "Doğal kuvvet",
    "INCORRECT OPERATION": "Hatalı işletme",
    "PIPE, WELD, OR JOINT FAILURE": "Boru, kaynak veya ek arızası",
    "EQUIPMENT FAILURE": "Ekipman arızası",
    "CORROSION FAILURE": "Korozyon",
}


def veri_yukle(yol: str) -> pd.DataFrame:
    """Sekmeyle ayrılmış PHMSA dosyasını okur. Dosya yarım kalmışsa son (eksik) satırı atar."""
    import io
    ham = Path(yol).read_bytes()
    if not ham.endswith(b"\n"):
        ham = ham[: ham.rfind(b"\n")]
    df = pd.read_csv(io.BytesIO(ham), sep="\t", encoding="latin-1", low_memory=False)
    return df.copy()


IL_NEDEN_TR = {
    "CORROSION FAILURE": "Korozyon",
    "MATERIAL FAILURE OF PIPE OR WELD": "Boru veya kaynak malzeme arızası",
    "NATURAL FORCE DAMAGE": "Doğal kuvvet",
    "EXCAVATION DAMAGE": "Kazı hasarı",
    "OTHER INCIDENT CAUSE": "Diğer / bilinmeyen",
    "OTHER OUTSIDE FORCE DAMAGE": "Diğer dış kuvvet",
    "EQUIPMENT FAILURE": "Ekipman arızası",
    "INCORRECT OPERATION": "Hatalı işletme",
}


def iletim_analizi(df, bas_yil=2010):
    """İletim/toplama hatları: yırtılma nedenleri ve ILI uygunluğu.
    bas_yil: analiz başlangıç yılı (eksik yıl varsa buradan dışarıda bırakılabilir)."""
    d = df[df["IYEAR"] >= bas_yil]
    r = d[d["RELEASE_TYPE"] == "RUPTURE"]
    neden = r["CAUSE"].value_counts()
    ili = r.dropna(subset=["INTERNAL_INSPECTION_IND"])
    koroz = ili["CAUSE"] == "CORROSION FAILURE"
    ili_tablo = [
        {"grup": "Korozyon yırtılmaları", "kayit": int(koroz.sum()),
         "ili_uygun_degil": int((ili[koroz]["INTERNAL_INSPECTION_IND"] == "NO").sum())},
        {"grup": "Diğer yırtılmalar", "kayit": int((~koroz).sum()),
         "ili_uygun_degil": int((ili[~koroz]["INTERNAL_INSPECTION_IND"] == "NO").sum())},
    ]
    for x in ili_tablo:
        x["oran_yuzde"] = round(x["ili_uygun_degil"] / x["kayit"] * 100, 1) if x["kayit"] else None
    return {
        "ozet": {"donem": f"{bas_yil}-{int(d['IYEAR'].max())}", "toplam_olay": int(len(d)),
                 "yirtilma": int(len(r)), "olum": int(d["FATAL"].sum()), "yarali": int(d["INJURE"].sum()),
                 "yirtilma_korozyon": int(neden.get("CORROSION FAILURE", 0)),
                 "yirtilma_malzeme": int(neden.get("MATERIAL FAILURE OF PIPE OR WELD", 0))},
        "yirtilma_neden": [{"neden": IL_NEDEN_TR.get(k, k), "yirtilma": int(v)} for k, v in neden.items()],
        "ili": ili_tablo,
    }


def neden_analizi(df):
    g = df.groupby("CAUSE").agg(olay=("CAUSE", "size"), olum=("FATAL", "sum"), yarali=("INJURE", "sum"))
    g = g.sort_values("olay", ascending=False).reset_index()
    g["neden"] = g["CAUSE"].map(NEDEN_TR).fillna(g["CAUSE"])
    return g[["neden", "olay", "olum", "yarali"]]


def eski_plastik_analizi(df):
    p = df[df["MATERIAL_INVOLVED"] == "PLASTIC"].copy()
    p["yil"] = pd.to_numeric(p["INSTALLATION_YEAR"], errors="coerce")
    p = p.dropna(subset=["yil"])
    p["grup"] = (p["yil"] < 1983).map({True: "1983 öncesi döşenen", False: "1983 ve sonrası döşenen"})
    p["boru_arizasi"] = p["CAUSE"] == "PIPE, WELD, OR JOINT FAILURE"
    g = p.groupby("grup").agg(olay=("grup", "size"), boru_ek_arizasi=("boru_arizasi", "sum")).reset_index()
    g["oran_yuzde"] = (g["boru_ek_arizasi"] / g["olay"] * 100).round(1)
    return g.sort_values("grup", ascending=False)


def bildirim_suresi(df, bas_yil=2018):
    f = "%m/%d/%Y %H:%M"
    a = pd.to_datetime(df["CONFIRMED_DISCOVERY_DATETIME"], errors="coerce", format=f)
    b = pd.to_datetime(df["NRC_RPT_DATETIME"], errors="coerce", format=f)
    dk = (b - a).dt.total_seconds() / 60
    m = (df["IYEAR"] >= bas_yil) & dk.notna() & (dk >= 0)
    d = dk[m]
    return {
        "donem": f"{bas_yil}+",
        "kayit": int(len(d)),
        "60dk_ustu": int((d > 60).sum()),
        "60dk_ustu_yuzde": round(float((d > 60).mean() * 100), 1),
        "medyan_dk": float(d.median()),
    }


def ntsb_capraz_kontrol(df, sehir, yil, ntsb_neden, rapor_no):
    kol = "LOCATION_CITY_NAME" if "LOCATION_CITY_NAME" in df else "ONSHORE_CITY_NAME"
    r = df[(df[kol].astype(str).str.upper() == sehir.upper()) & (df["IYEAR"] == yil)]
    if r.empty:
        return None
    r = r.iloc[0]
    f = "%m/%d/%Y %H:%M"
    a = pd.to_datetime(r["CONFIRMED_DISCOVERY_DATETIME"], errors="coerce", format=f)
    b = pd.to_datetime(r["NRC_RPT_DATETIME"], errors="coerce", format=f)
    return {
        "rapor_no": rapor_no,
        "phmsa_rapor_no": str(r["REPORT_NUMBER"]),
        "operator": r["NAME"],
        "phmsa_neden": {**NEDEN_TR, **IL_NEDEN_TR}.get(r["CAUSE"], r["CAUSE"]) + " / " + str(r["CAUSE_DETAILS"]).title(),
        "ntsb_neden": ntsb_neden,
        "kesin_tespit": str(r["CONFIRMED_DISCOVERY_DATETIME"]),
        "nrc_bildirim": str(r["NRC_RPT_DATETIME"]),
        "bildirim_dk": None if pd.isna(a) or pd.isna(b) else int((b - a).total_seconds() / 60),
        "son_rapor_tarihi": str(r["REPORT_RECEIVED_DATE"]),
    }


def calistir(veri, cikti, iletim=None):
    df = veri_yukle(veri)
    out = Path(cikti)
    out.mkdir(parents=True, exist_ok=True)
    sonuc = {
        "ozet": {
            "toplam_olay": int(len(df)), "olum": int(df["FATAL"].sum()), "yarali": int(df["INJURE"].sum()),
            "tutusma": int((df["IGNITE_IND"] == "YES").sum()), "patlama": int((df["EXPLODE_IND"] == "YES").sum()),
            "ilk_yil": int(df["IYEAR"].min()), "son_yil": int(df["IYEAR"].max()),
        },
        "neden": neden_analizi(df).to_dict(orient="records"),
        "plastik": eski_plastik_analizi(df).to_dict(orient="records"),
        "bildirim": bildirim_suresi(df),
        "capraz": ntsb_capraz_kontrol(
            df, "SOUTH JORDAN", 2024,
            "Malzeme: 1976 Aldyl A PE ana hatta kaya baskısından duvar boyu çatlak", "NTSB/PIR-26/02"),
    }
    if iletim:
        il = veri_yukle(iletim)
        sonuc["iletim"] = iletim_analizi(il)
        sonuc["capraz_iletim"] = ntsb_capraz_kontrol(
            il, "HILLSBORO", 2020,
            "Heyelan analizi belirsizlikleri (kaynak kusuru, heyelan ivmesi) hesaba katmadı", "NTSB/PIR-22/01")
    (out / "phmsa_dagitim_ozet.json").write_text(json.dumps(sonuc, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return sonuc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("veri")
    ap.add_argument("--cikti", default="cikti")
    ap.add_argument("--iletim", help="incident_gas_transmission_gathering_*.txt (opsiyonel)")
    a = ap.parse_args()
    print(json.dumps(calistir(a.veri, a.cikti, a.iletim), ensure_ascii=False, indent=2, default=str))
