"""
Boru Hattı Rapor Okuma Ajanı (v0.1)
====================================
NTSB kaza raporlarını (PDF) okur, yapılandırılmış alanlar çıkarır ve
olayı 49 CFR Part 191 (ABD gaz boru hattı raporlama kuralları) açısından kontrol eder.

Araçlar:
  1. pdf_metin()        -> PDF'ten metin (pdftotext)
  2. llm_cikar()        -> Claude ile JSON şemasına göre alan çıkarımı (ANTHROPIC_API_KEY gerekir)
  3. cfr191_kontrol()   -> kural tabanlı mevzuat kontrolü (LLM gerektirmez)

Kullanım:
  python metin_ajani.py rapor1.pdf rapor2.pdf --cikti cikti/      (API ile; pip install pypdf)
  python metin_ajani.py --json rapor_cikarimlari.json --cikti cikti/ (hazır çıkarımla)

Not: Mevzuat kontrolü bilgilendirme amaçlıdır; hukuki değerlendirme değildir.
"""

import argparse
import json
import os
import subprocess
from pathlib import Path

CIKARIM_SEMASI = {
    "rapor_no": "str", "baslik": "str", "yer": "str", "tarih": "YYYY-MM-DD", "operator": "str",
    "sistem_tipi": "Doğalgaz iletim hattı | Doğalgaz dağıtım hattı | Tehlikeli sıvı iletim hattı | Toplama hattı | LNG",
    "madde": "str", "boru": "çap, malzeme, yapım yılı", "olum": "int", "yarali": "int",
    "etki": "str (hasar $, salım hacmi, tahliye)", "hasar_mekanizmasi": "str",
    "kok_neden_kategorisi": "list[str]", "olasi_neden_ozeti": "str",
    "denetim_bulgulari": "ILI / kaçak taraması / önceki uyarılar", "tespit_gecikmesi_saat": "int | null",
    "dersler": "list[str]",
}

# 49 CFR 191.3 "Incident" eşikleri (11/30/2026 itibarıyla)
ESIK_MULK_HASARI_USD = 122_000
ESIK_GAZ_KAYBI_FT3 = 3_000_000


def pdf_metin(yol: str) -> str:
    """Önce pypdf (Windows'ta ek kurulum gerektirmez), yoksa pdftotext kullanır."""
    try:
        from pypdf import PdfReader
        return "\n".join((s.extract_text() or "") for s in PdfReader(yol).pages)
    except ImportError:
        return subprocess.run(["pdftotext", "-layout", yol, "-"], capture_output=True, text=True, check=True).stdout


def llm_cikar(metin: str) -> dict:
    import anthropic
    istemci = anthropic.Anthropic()
    yanit = istemci.messages.create(
        model="claude-sonnet-5-5",
        max_tokens=2000,
        system="Sen bir boru hattı bütünlüğü uzmanısın. Sadece rapordaki bilgileri kullan, uydurma. "
               "Bilinmeyen alanlara null yaz. Yanıtın yalnızca geçerli JSON olsun. Metinleri Türkçe yaz.",
        messages=[{"role": "user", "content":
                   f"Bu NTSB raporundan şu şemaya göre alan çıkar:\n{json.dumps(CIKARIM_SEMASI, ensure_ascii=False)}"
                   f"\n\nRAPOR:\n{metin[:150_000]}"}],
    )
    t = yanit.content[0].text.strip().removeprefix("```json").removesuffix("```")
    return json.loads(t)


def _sayi(metin: str | None) -> float | None:
    """'11,7 milyon $' veya '1.030.443 $' gibi ifadelerden dolar değerini yaklaşık çıkarır."""
    import re
    if not metin:
        return None
    m = re.search(r"([\d.,]+)\s*milyon\s*\$", metin)
    if m:
        return float(m.group(1).replace(".", "").replace(",", ".")) * 1e6
    m = re.search(r"([\d.]{5,})\s*\$", metin)
    if m:
        return float(m.group(1).replace(".", ""))
    return None


def cfr191_kontrol(r: dict) -> dict:
    tip = (r.get("sistem_tipi") or "").lower()
    sonuc = {"rapor_no": r.get("rapor_no"), "kapsam": None, "olay_mi": None, "gerekceler": [],
             "yukumlulukler": [], "dikkat": []}

    if "sıvı" in tip or "petrol" in (r.get("madde") or "").lower():
        sonuc["kapsam"] = "49 CFR 191 KAPSAM DIŞI — tehlikeli sıvı hatları 49 CFR 195 ile düzenlenir"
        sonuc["dikkat"].append("Bildirim ve raporlama 49 CFR 195 (Subpart B) kurallarına göre değerlendirilmeli.")
        return sonuc

    sonuc["kapsam"] = "49 CFR 191 (gaz boru hattı)"
    olay = False
    if (r.get("olum") or 0) > 0:
        olay = True
        sonuc["gerekceler"].append("Ölüm var → §191.3 (1)(i) karşılanıyor")
    hasar = _sayi(r.get("etki"))
    if hasar and hasar >= ESIK_MULK_HASARI_USD:
        olay = True
        sonuc["gerekceler"].append(f"Tahmini mülk hasarı ≈ {hasar:,.0f} $ ≥ {ESIK_MULK_HASARI_USD:,} $ → §191.3 (1)(ii)")
    sonuc["olay_mi"] = olay

    if olay:
        sonuc["yukumlulukler"].append("§191.5: Kesin tespitten sonra en geç 1 saat içinde NRC'ye (800-424-8802) bildirim")
        sonuc["yukumlulukler"].append("§191.5(c): 48 saat içinde ilk bildirimi güncelle/teyit et (salım, ölü/yaralı tahmini)")
        if "dağıtım" in tip:
            sonuc["yukumlulukler"].append("§191.9: 30 gün içinde PHMSA F 7100.1 olay raporu (dağıtım)")
        else:
            sonuc["yukumlulukler"].append("§191.15: 30 gün içinde PHMSA F 7100.2 olay raporu (iletim/toplama)")

    bulgu = (r.get("denetim_bulgulari") or "") + " " + (r.get("hasar_mekanizmasi") or "")
    if any(k in bulgu.lower() for k in ["heyelan", "zemin hareketi", "boru hareketi"]):
        sonuc["dikkat"].append("Olay öncesi zemin/boru hareketi kaydı var → §191.23(a)(3) 'güvenlikle ilgili durum' "
                               "raporu gerekip gerekmediği değerlendirilmeli (hizmet verebilirliği bozan çevresel hareket).")
    if "korozyon" in bulgu.lower() and "iletim" in tip:
        sonuc["dikkat"].append("Korozyon bulgusu → §191.23(a)(1) kapsamında güvenlikle ilgili durum olup olmadığı kontrol edilmeli.")
    if (r.get("tespit_gecikmesi_saat") or 0) > 1:
        sonuc["dikkat"].append(f"Tespit/izolasyon {r['tespit_gecikmesi_saat']} saat sürdü → 1 saatlik bildirim süresi "
                               "'kesin tespit' anından başlar; tespit sürecinin hızı ayrıca denetlenmeli.")
    return sonuc


def calistir(pdfler: list[str], hazir_json: str | None, cikti: str) -> list[dict]:
    if hazir_json:
        raporlar = json.loads(Path(hazir_json).read_text(encoding="utf-8"))
    else:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("PDF'ten çıkarım için ANTHROPIC_API_KEY gerekli (veya --json kullanın).")
        raporlar = [llm_cikar(pdf_metin(p)) | {"kaynak_dosya": Path(p).name} for p in pdfler]
    for r in raporlar:
        r["cfr191"] = cfr191_kontrol(r)
    Path(cikti).mkdir(parents=True, exist_ok=True)
    (Path(cikti) / "rapor_analizleri.json").write_text(json.dumps(raporlar, ensure_ascii=False, indent=2), encoding="utf-8")
    return raporlar


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pdfler", nargs="*")
    ap.add_argument("--json")
    ap.add_argument("--cikti", default="cikti")
    a = ap.parse_args()
    for r in calistir(a.pdfler, a.json, a.cikti):
        print(f"\n{r['rapor_no']} | {r['baslik']}\n  Kapsam: {r['cfr191']['kapsam']}\n  Olay mı: {r['cfr191']['olay_mi']}")
        for g in r["cfr191"]["gerekceler"] + r["cfr191"]["yukumlulukler"] + r["cfr191"]["dikkat"]:
            print("  -", g)
