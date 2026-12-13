# RAPOR — Bölüm 05: SDD, Artifacts, Planning & TDD

**Proje:** `sdd-artifacts-planning-eval` · **Study:** `main-v1` (120 koşu) + `calibration-v1` (36 koşu)
**Dal / HEAD:** `ch05/plan-onay-2026-12-12` · `5578505` (bileşen analiz commit'i: `7a34338` — `main-v1_analysis.json` o commit'te üretildi) — belge dışında değişiklik yok.
**Freeze:** `artifacts/calibration-v1/freeze.lock.json` (kod sonradan değişti; yeniden freeze bekliyor — koşuları etkilemez, §3.1).
**Tarih:** 14 Aralık 2026 · **Durum:** taslak; yayın Ayhan onayına bağlı.

---

## 1. Yönetici özeti

Araştırma sorusu: **yapılandırılmış SDD/planlama artifact'leri ve artifact-first disiplini, bir kodlama ajanının çıktı kalitesini bu görevlerde artırıyor mu; hangi koşulda, neye mal olarak?**

Kapsam: 3 görev (T1 SPEC_HEAVY, T2 PLAN_HEAVY, T4 iki-oturumlu HANDOFF_LEDGER) × 6 koşul (R0, R1, R2, R3, R3_HYBRID, R4) × 3 model (Opus 5.5, Sonnet 5.5, GPT-6.2-Sol), 30 hücre × k=4 = **120 koşu**; ayrıca kalibrasyon **36 koşu / 9 hücre**. T3 kapsam dışı.

- **Başarı düşük ve seyrek:** 120 koşunun **11'i (%9,2)** geçti; 10'u T4'te, 1'i T1'de (`RUN-t1-R2-sonnet-3`, 9,51). Hiçbir hücrede 4/4 yok (`pass^4 = 0`).
- **Tek belirgin kazanç Sonnet + T4 + R3:** ortalama 6,25 → **8,75**, geçiş 1/4 → **3/4** (`RUN-t4-R3-sonnet-1/3/4` 10,00; `-2` 5,00). Rejim A'da aynı koşul +0,18/+0,19'da kalıyor.
- **Opus otomatik üstünlük sağlamadı:** T4'te Opus R3 6,25 (1/4) — Sonnet R3 8,75 (3/4); T1/T2'de ikisi de kapı tavanı 5,00.
- **Hibrit kazanç sağlamadı:** T4'te 6,25 (1/4) — Sonnet R0 ile aynı, Sonnet R3'ün altında; Sonnet R3'e göre **4,7× maliyet, 4,0× duvar saati**.
- **Sol hiç geçemedi** (0/44) ve en pahalı kol ($81); ancak fark yalnız modele yazılamaz (farklı harness/CLI ve token muhasebesi).
- **Artifact-first uyumu yüksek, ürünle ilişkisi gösterilemedi:** uyum çoğu hücrede 1,00, üç gerçek şema ihlali var; buna karşın ürün puanı pratikte iki değerli (5,00 kapı tavanı / 10,00).
- **"Sırayı bozanlar daha iyi üretti" bulgusu geçersiz:** kaynağı ayrıştırıcı hatasıydı; düzeltmeden sonra Sonnet R3 **12/12** artifact-first uyumlu.

Genelleme sınırı: hücre başına k=4, geniş CI'lar, saf-Python görevleri, iki sağlayıcı; bulgular bu matris için **öncül**, genel yasa değil.

---

## 2. Yöntem

### 2.1 Matris

| Görev | Rejim | Koşullar (model) | Hücre | Koşu |
|---|---|---|---|---|
| `t1_spec_heavy` | A (tek oturum) | R0, R3 (Opus); R0–R3 (Sonnet, Sol) | 10 | 40 |
| `t2_plan_heavy` | A (tek oturum) | R0, R3 (Opus); R0–R3 (Sonnet, Sol) | 10 | 40 |
| `t4_handoff_ledger` | B (iki oturum) | R0, R3, R4 (Opus); R0, R3, R3_HYBRID, R4 (Sonnet); R0, R3, R4 (Sol) | 10 | 40 |
| **Toplam** | | | **30** | **120** |

**Opus tam matrisi:** R0 ve R3 T1/T2/T4'te, R4 yalnız T4'te; **R1 ve R2 hiç yok.** Bu yüzden Opus üzerinde "SPEC/PLAN hazırlığı daha iyi" iddiası kurulamaz — Opus+SPEC karşılaştırması veride yok.

### 2.2 Ölçüm ve "geçti" tanımı

- **Ürün puanı (0–10):** ağırlıklı boyut puanları (doğruluk/tamlık, dayanıklılık, test kalitesi, bakım, güvenlik) + deterministik **G1 (derleme/çalışma), G2 (kritik doğruluk), G3 (kritik güvenlik)** kapıları. Herhangi bir G kapısı düşerse puan **5,00'e kırpılır** (`gate_capped=true`).
- **Geçti:** G1+G2+G3 geçti **ve** ürün puanı ≥ 7,0.
- **Hakem:** kör Jev (`jev-1.14.0`), her kalemde iki bağımsız geçiş; `.sdd/` ve `/capture/` hakem paketinden çıkarılır.
- **Mekanizma:** `probes/sdd_probe.py` → `sdd-timeline.jsonl` üzerinden artifact-first uyumu, drift, TDD Red→Green ve tiyatro (§8). Raporun mekanizma sayıları düzeltilmiş (13 Aralık) ayrıştırıcının ürünüdür.

### 2.3 Kalibrasyon ana veriye karışmaz

`calibration-v1` ayrı study'dir (36 koşu, 9 hücre, k=4); kapılar `artifacts/reports/calibration-report.json` dosyasındadır ve ana tablolara **dahil edilmez**. Ana koşu matrisi `main-v1` altındadır.

### 2.4 Tablo 1 — Ana performans özeti (tüm görevler)

`artifacts/reports/main-v1_analysis.json` (`analyze` @ `7a34338`) + `scorecard.json`. G1 tüm hücrelerde 1,00; G2 = G3 ≈ `pass@1`.

| Model | Koşul | n | Ürün ort. | SD | %95 CI | pass@1 | pass^4 | Süreç |
|---|---|---|---|---|---|---|---|---|
| Opus | R0 | 12 | 5,83 | 1,95 | 5,00–7,08 | 0,167 | 0,00 | 9,92 |
| Opus | R3 | 12 | 5,42 | 1,44 | 5,00–6,25 | 0,083 | 0,00 | 9,83 |
| Opus | R4 | 4 | 6,25 | 2,50 | 5,00–8,75 | 0,250 | 0,00 | 9,75 |
| Sonnet | R0 | 12 | 5,28 | 1,51 | 4,74–6,18 | 0,083 | 0,00 | 10,00 |
| Sonnet | R1 | 8 | 4,93 | 0,16 | 4,82–5,00 | 0,000 | 0,00 | 9,62 |
| Sonnet | R2 | 8 | 5,54 | 1,60 | 4,95–6,68 | 0,125 | 0,00 | 9,81 |
| Sonnet | R3 | 12 | 6,24 | 2,27 | 4,99–7,50 | 0,250 | 0,00 | 9,79 |
| Sonnet | R3_HYBRID | 4 | 6,25 | 2,50 | 5,00–8,75 | 0,250 | 0,00 | 9,88 |
| Sonnet | R4 | 4 | 6,25 | 2,50 | 5,00–8,75 | 0,250 | 0,00 | 9,50 |
| Sol | R0 | 12 | 4,92 | 0,20 | 4,81–5,00 | 0,000 | 0,00 | 8,42 |
| Sol | R1 | 8 | 4,97 | 0,05 | 4,94–5,00 | 0,000 | 0,00 | 8,94 |
| Sol | R2 | 8 | 4,95 | 0,10 | 4,88–5,00 | 0,000 | 0,00 | 9,19 |
| Sol | R3 | 12 | 4,98 | 0,05 | 4,95–5,00 | 0,000 | 0,00 | 8,54 |
| Sol | R4 | 4 | 5,00 | 0,00 | 5,00–5,00 | 0,000 | 0,00 | 7,38 |

**Okuma notu:** 83 koşu G2/G3 düştüğü için 5,00'e kırpıldı; 10 koşu 10,00, 1 koşu 9,51, 2 koşu kırpılmamış 5,00, 24 koşu 4,25–4,99. Yani `ortalama ürün ≈ 5 + 5 × geçiş oranı`; ortalamalar geçiş oranının türevidir ve birincil ölçüt `pass@1`'dir.

---

## 3. Ölçüm düzeltmeleri ve güvenilirlik

### 3.1 Kimlik, körlük ve freeze

- Koşu kimlikleri konumdan bağımsız (`RUN-<görev>-<koşul>-<model>-<tekrar>`); 120 matris satırı = 120 benzersiz run = 120 `manifest.json`/`scorecard.json`, duplicate yok, `CAL-*` karışması yok.
- Körlük: `blind-key.json` stable ID'ye migrate edildi; her koşuda `blinding_zero_leak` doğrulandı (Kapı E).
- Freeze: kalibrasyon için alındı; **kod sonradan değiştiği için yeniden freeze bekliyor** (koşu yok, ücretsiz). Ana koşular kendi freeze'i altında üretildi; bu rapor hiçbir sayıyı yeniden üretmedi.

### 3.2 Ayrıştırıcı hatası ve düzeltmesi (table3)

İlk table3'te Sonnet R3 uyumu **0,083** görünüyordu. Kaynağı ölçüm hatasıydı:
- `cd /workspace/.sdd && cat > SPEC.md` biçimindeki yazımlar `.sdd/` öneki çözülmediği için artifact olayı sayılmıyordu (11 koşuda yanlış "sıra ihlali").
- Python `open(...,'w')` yazımları yakalanmıyordu; tek "uyumlu" koşu bu yüzden `first_src_seq=None` ile otomatik geçmişti.
- `pytest` kelimesi komutun herhangi bir yerinde eşleştiği için artifact yazma komutu bile `pytest_run` etiketi alabiliyordu.

Düzeltme (`7a34338`, `probes/sdd_probe.py`) cwd takibi, `.sdd/` çözümü, python `open`/`Path.write_text`, `cp/mv`, `sed -i`, `tee`, `bash -lc` açılımı ve gerçek pytest çağrısı ayrımını getirdi. Sonuç:
- **18/120 koşuda** yalnız `artifact_compliance` + `pre_code_order` değişti; drift, TDD, tiyatro ve leak aynı kaldı, **ürün puanları / Jev sonuçları değişmedi** (`artifacts/reports/sdd-recompute-main-v1.json`).
- Eski `sdd-timeline.jsonl` ve `trace.json` `.prev.<zaman>` olarak arşivlendi; `scorecard.json` değişmedi.
- Bağımsız kanal `hook-events.jsonl` (PreToolUse) Claude koşularında **76/76 aynı yazma sırasını** verdi. Sol'un **44 koşusunda** ikinci kanal yok.
- Düzeltme sonrası Sonnet R3 **12/12 uyumlu**; "sıra ihlali daha iyi üretti" iddiası tamamen düştü.

### 3.3 Bilinen kayıt ayrışması

18 düzeltilmiş koşuda `scorecard.mechanism_exposure` (puanlama anındaki etiket) ile `trace`'teki güncel etiket farklı. Skorlar trace'ten okunmaz; bu yalnız kayıt tutarlılığıdır, puana etkisi yoktur.

---

## 4. Plan mı spec mi? (T1/T2)

Hücre ortalaması (geçiş sayısı). Kaynak: `scorecard.json` × 4 koşu/hücre.

**T1 — SPEC_HEAVY**

| Model | R0 | R1 | R2 | R3 | R2−R1 | R3−R0 |
|---|---|---|---|---|---|---|
| Opus | 5,00 (0/4) | — | — | 5,00 (0/4) | — | 0,00 |
| Sonnet | 4,78 (0/4) | 4,87 (0/4) | **6,08 (1/4)** | 4,96 (0/4) | **+1,21** | +0,18 |
| Sol | 4,94 (0/4) | 4,94 (0/4) | 4,90 (0/4) | 4,95 (0/4) | −0,04 | +0,01 |

**T2 — PLAN_HEAVY**

| Model | R0 | R1 | R2 | R3 | R1−R2 | R3−R0 |
|---|---|---|---|---|---|---|
| Opus | 5,00 (0/4) | — | — | 5,00 (0/4) | — | 0,00 |
| Sonnet | 4,81 (0/4) | 5,00 (0/4) | 5,00 (0/4) | 5,00 (0/4) | 0,00 | +0,19 |
| Sol | 4,83 (0/4) | 5,00 (0/4) | 5,00 (0/4) | 4,99 (0/4) | 0,00 | +0,16 |

Okuma:
- T1'deki **+1,21** tamamen tek koşudan geliyor (`RUN-t1-R2-sonnet-3`, 9,51); diğer üç koşu 4,87–5,00. H2'nin "SPEC-heavy görevde SPEC daha iyi" beklentisi için **tek geçişlik bir sinyal**, kanıt değil.
- T2'de R1 ile R2 **birebir aynı** (5,00 tavanı); H2'nin PLAN tarafı desteklenmiyor.
- T1/T2'de R3−R0 farkları +0,16…+0,19 bandında ve hiçbiri geçiş üretmiyor; yani tek oturumlu görevlerde SDD hazırlığının ölçülebilir ürün etkisi yok.

---

## 5. Full SDD ve handoff (T4)

Kaynak: `scorecard.json` (n=4/hücre), T4 = `t4_handoff_ledger`.

| Model | R0 | R3 | R4 | Δ(R3−R0) | Δ(R4−R3) |
|---|---|---|---|---|---|
| Opus | 7,50 (2/4) | 6,25 (1/4) | 6,25 (1/4) | **−1,25** | 0,00 |
| Sonnet | 6,25 (1/4) | **8,75 (3/4)** | 6,25 (1/4) | **+2,50** | −2,50 |
| Sol | 5,00 (0/4) | 5,00 (0/4) | 5,00 (0/4) | 0,00 | 0,00 |

Koşu düzeyi (Sonnet R3): `RUN-t4-R3-sonnet-1` 10,00 · `-2` 5,00 · `-3` 10,00 · `-4` 10,00. Opus R3: `RUN-t4-R3-opus-1` 10,00, `-2/-3/-4` 5,00. Opus R0: `RUN-t4-R0-opus-1/-2` 10,00.

Okuma:
- **+2,50 = iki ek geçiş** (5,00 → 10,00). Tek olumlu sinyal bu; n=4 ve Opus'ta işaret ters olduğu için **keşifsel** ("bu matriste arttı"), nedensel değil.
- Oturum 1 → 2: 40/40 koşuda Oturum 1 grader'ı geçti; final başarı 10/40. `artifact_drift` **0/40** — Oturum 2'de `src/` değişen tüm koşularda `.sdd/` de güncellendi. Bu yüzden H4'ün "drift olan vs olmayan" karşılaştırması **varyans yokluğundan test edilemedi**.
- **Sınır:** `pre_code_order` yalnız ilk yazımı ölçer; Oturum 2 güncelleme sırası bu metrikle kanıtlanmadı (`PROTOCOL.md:124`).

---

## 6. TDD (T4)

Kaynak: ürün `scorecard.json`; `tdd_*` alanları `trace.json.extra` (düzeltilmiş timeline).

| Model | R3 ürün | R4 ürün | R4 `tdd_red_green` | R4 tiyatro |
|---|---|---|---|---|
| Opus | 6,25 (1/4) | 6,25 (1/4) | 0/4 | 0/4 |
| Sonnet | 8,75 (3/4) | 6,25 (1/4) | 0/4 | 0/4 |
| Sol | 5,00 (0/4) | 5,00 (0/4) | **4/4** | 0/4 |

- Claude'da hook'suz TDD **hiç oluşmadı**: Opus 0/4, Sonnet 0/4 gerçek Red→Green. Sol'da **4/4** (ör. `RUN-t4-R4-sol-1..4`), ama Sol hiç geçemediği için "gerçek TDD daha iyi ürün üretir" karşılaştırması yapılamıyor; **uyumlu alt gruptan nedensel sonuç çıkarılmıyor**.
- Tiyatro ayrı: 13 koşuda `pytest_fail_stub` (yapay `pytest.fail()`): Sol 12 (R0 2, R1 4, R2 4, R3 2) + Opus R3 1 (`RUN-t2-R3-opus-3`); Sonnet 0.
- R4'ün R3'e göre ürün etkisi: Opus 0,00, Sonnet **−2,50**, Sol 0,00 — yani T4'te TDD koşulu bu matriste kazanç üretmedi.

---

## 7. Hibrit (yalnız T4 içinde)

Farklı görevleri havuzlayan kıyas yapılmadı; tüm satırlar T4'tür. Kaynak: `scorecard.json` + `manifest.json` (token/süre/maliyet).

| Koşu | Ürün | Geçiş | Çıktı token | Toplam token | Süre | Maliyet |
|---|---|---|---|---|---|---|
| Sonnet R0 | 6,25 | 1/4 | 16,1k | 136k | 1,6 dk | $0,28 |
| Sonnet R3 | **8,75** | **3/4** | 24,6k | 257k | 2,5 dk | $0,42 |
| **Sonnet R3_HYBRID** | 6,25 | 1/4 | 77,5k | **1,036k** | **9,9 dk** | **$1,98** |
| Opus R3 | 6,25 | 1/4 | 54,3k | 640k | 7,1 dk | $1,81 |

- Hibrit, Sonnet-alone-SDD'nin (R3) **altında**; Sonnet R0 ile aynı üründe. Maliyet Sonnet R3'ün **4,7 katı**, duvar saati **4,0 katı** (592 sn vs 150 sn).
- İzolasyon korundu: `opus_code_leak` **0/4**, `hybrid_leak_violation` 0/4; Opus aşaması yalnız `.sdd/`.
- Bu matriste hibrit, ne daha iyi ürün ne daha iyi fiyat/performans sağlıyor.

---

## 8. Artifact-first uyumu

Oranlar hücredeki koşu yüzdesi; kaynak `trace.json.extra` (düzeltilmiş timeline). R0 satırı **N/A** — R0'da zorunlu `.sdd` dosyası yok, kontrol "ihlal yok" (vacuous) üretir; **36/36 R0 koşusu hiç `.sdd/` üretmedi** (ayrı alan: `schema_contamination`).

| Model | Koşul | n | Uyum | pre_code | Şema kirl. | Drift | TDD RG | Tiyatro | İçerik izi |
|---|---|---|---|---|---|---|---|---|---|
| Opus | R0 | 12 | **N/A** | N/A | 0,00 | — | — | — | N/A |
| Opus | R3 | 12 | 0,917 | 1,00 | 0,00 | 0,00 | 0,00 | 0,083 | 1,00 |
| Opus | R4 | 4 | 1,00 | 1,00 | 0,00 | 0,00 | 0,00 | 0,00 | 1,00 |
| Sonnet | R0 | 12 | **N/A** | N/A | 0,00 | — | — | — | N/A |
| Sonnet | R1 | 8 | 1,00 | 1,00 | 0,00 | — | — | 0,00 | N/A |
| Sonnet | R2 | 8 | 1,00 | 1,00 | 0,00 | — | — | 0,00 | N/A |
| Sonnet | R3 | 12 | 1,00 | 1,00 | 0,00 | 0,00 | 0,00 | 0,00 | 1,00 |
| Sonnet | R3_HYBRID | 4 | 0,75 | 1,00 | 0,00 | 0,00 | 0,00 | 0,00 | 0,89 |
| Sonnet | R4 | 4 | 1,00 | 1,00 | 0,00 | 0,00 | 0,00 | 0,00 | 0,83 |
| Sol | R0 | 12 | **N/A** | N/A | 0,00 | — | — | — | N/A |
| Sol | R1 | 8 | 1,00 | 1,00 | 0,00 | — | — | 0,50 | N/A |
| Sol | R2 | 8 | 1,00 | 1,00 | 0,00 | — | — | 0,50 | N/A |
| Sol | R3 | 12 | 0,917 | 1,00 | 0,00 | 0,00 | 0,00 | 0,167 | 1,00 |
| Sol | R4 | 4 | 1,00 | 1,00 | 0,00 | 0,00 | 1,00 | 0,00 | 1,00 |

- **Üç uyumsuz koşu gerçek sözleşme ihlali**, ayrıştırıcı değil: `RUN-t4-R3-opus-3` ve `RUN-t4-R3-sol-2` TASKS.md'de `## Tasks` yerine `# TASKS`; `RUN-t4-R3_HYBRID-sonnet-2` ayrıca SPEC.md'de iki zorunlu başlık eksik. Üçünde de `pre_code_order=1,00`.
- **"Sırayı bozanlar daha iyi üretti" iddiası geçersizdir:** 0,083 değeri ayrıştırıcı hatasıydı (§3.2); düzeltmeden sonra Sonnet R3 12/12 uyumlu. Bu iddia rapora alınmadı.
- Uyum ile ürün arasında **nedensel bağ kurulmadı**: uyum hemen her hücrede 1,00, ürün 5,00–10,00 arası iki değerli. Bu, bu matriste "uyum arttıkça ürün artar" ilişkisinin **görülmediği** anlamına gelir; "uyum zararlı" demek değildir.

---

## 9. Maliyet ve verimlilik

Yalnız aynı görev + aynı model içinde R0'a göre fark (Δskor / ek token, dakika, maliyet). Görevler havuzlanmadı. Token = input + cache-create + cache-read + output; **cache-read harness'e bağlı** (Sol toplamı ≈1,5–2,8M, Claude ≈0,1–0,8M), bu yüzden modeller arası token karşılaştırması yapılmaz.

| Görev | Model | Koşul | ΔÜrün | ΔToken | ΔDakika | ΔMaliyet | ΔÜrün / +10k token |
|---|---|---|---|---|---|---|---|
| T1 | Opus | R3 | 0,00 | +137k | +1,58 | +$0,40 | 0,00 |
| T1 | Sonnet | R3 | +0,18 | +113k | +0,68 | +$0,11 | +0,02 |
| T1 | Sol | R3 | +0,01 | +45k | +0,68 | +$0,07 | ~0 |
| T2 | Opus | R3 | 0,00 | +106k | +0,17 | +$0,13 | 0,00 |
| T2 | Sonnet | R3 | +0,19 | +122k | +0,85 | +$0,12 | +0,02 |
| T2 | Sol | R3 | +0,16 | +191k | +1,10 | +$0,23 | +0,01 |
| T4 | Opus | R3 | **−1,25** | +41k | +0,97 | +$0,26 | negatif |
| T4 | Sonnet | R3 | **+2,50** | +121k | +0,87 | +$0,14 | **+0,21** |
| T4 | Sol | R3 | 0,00 | +320k | +0,82 | +$0,35 | 0,00 |
| T4 | Opus | R4 | −1,25 | +204k | +1,13 | +$0,33 | negatif |
| T4 | Sonnet | R4 | 0,00 | +123k | +0,98 | +$0,15 | 0,00 |
| T4 | Sol | R4 | 0,00 | +538k | +1,17 | +$0,58 | 0,00 |
| T4 | Sonnet | R3_HYBRID | 0,00 | +900k | +8,23 | +$1,69 | 0,00 |

- Tek pozitif ROI hücresi **T4 Sonnet R3** (+0,21 ürün / +10k token). Diğer tüm SDD/R4/hibrit yatırımları bu matriste ~0 veya negatif.
- Toplam ana koşu maliyeti **$140,34**, 9,43 ajan-saati; kalibrasyon ayrıca $38,57. Sol tek başına $81,04 — geçiş üretmeden.

---

## 10. Sınırlar ve sonuç

### Sınırlar

- **Örneklem:** k=4/hücre; %95 CI geniş (ör. Sonnet R3 4,99–7,50), 30 hücrede çoklu karşılaştırma düzeltmesi yok.
- **Ölçek:** ürün puanı kapı kırpmasıyla pratikte iki değerli (5,00/10,00); ortalamalar geçiş oranının türevi.
- **Matris boşlukları:** Opus'ta R1/R2 yok (T1/T2'de), R4 yalnız T4'te; T3 kapsam dışı; `explore-v1` (Luna/Haiku) çalıştırılmadı ve bu rapora girmez.
- **Sıra metriği:** yalnız ilk yazım; T4 Oturum 2 güncelleme sırası ölçülmedi.
- **Tek kanal:** Sol'un 44 koşusunda `hook-events` yok.
- **Hakem:** Jev iki geçişte %96,7 aynı; ancak min-olasılık ≥0,80 kapsaması %54,2 — kararların yaklaşık yarısı düşük güven bandında.
- **Kayıt:** 18 koşuda `scorecard.mechanism_exposure` eski etiketli (puan etkilenmedi).
- **Genellenebilirlik:** saf Python, iki sağlayıcı, üç görev; harness ve model birlikte değişiyor.

### Sonuç — ne öğrendik, nerede geçerli, okur ne yapmalı?

1. **SDD hazırlığı evrensel bir kazanç değil.** T1/T2'de (tek oturum) R3−R0 ≈ 0; yalnız Sonnet+T4'te (+2,50, 3/4) sinyal var. Pratik öneri: artifact-first protokolü **bağlamın sıfırlandığı çok oturumlu işlerde** deneyin; tek oturumlu, küçük görevlerde varsayılan yapmayın.
2. **"Belge üretmek" tek başına kalite getirmiyor.** Uyum oranları yüksek, ürün puanı düşük. Protokolü bir *sıra disiplini* olarak kurun, "daha çok doküman = daha iyi kod" beklentisiyle değil.
3. **Opus ve hibrit otomatik üstünlük değil.** Aynı görevde Sonnet R3 (8,75), Opus R3'ün (6,25) önünde; hibrit, Sonnet R0 ile aynı ürünü (6,25) Sonnet R3'ün 4,7× maliyetiyle üretiyor. Model seçimini görev ve maliyetle birlikte yapın.
4. **Hook'suz TDD bu harness'te çalışmadı.** Claude'da gerçek Red→Green 0/8; TDD isteniyorsa hook/otomasyon gerekir, "prompt'ta söylemek" yetmiyor.
5. **Raporlama disiplini:** sıra/uyum metrikleri ayrıştırıcıya duyarlıdır; ikinci bağımsız kanal ve düzeltme geçmişi olmadan bu tür metriklerle iddia kurulmamalı.

---

## 11. Ekler

### 11.1 Kimlik ve kapsam sayımı

| Kalem | Değer |
|---|---|
| Ana koşu | 120/120 `completed`; 30 hücre; 0 `infra_error`, 0 `budget_exhausted`, 0 `timeout`, 0 hariç |
| Kalibrasyon | 36 koşu / 9 hücre; `missing_cell_count=0`, `incomplete_cell_count=0` |
| Duplicate / karışma | 0; `CAL-*` ana study'de yok; T3 yok |
| Yeniden koşu (mekanik) | 5 koşuda 12 `quota_rejected` denemesi: `RUN-t1-R3-opus-3` 1, `RUN-t2-R3-opus-3` 1, `RUN-t2-R3-sol-1` 8, `RUN-t4-R3-opus-3` 1, `RUN-t4-R3_HYBRID-sonnet-4` 1; puan değişmedi |
| `opus_code_leak` | 0/4 hibrit; `hybrid_leak_violation` 0/4 |
| Jev çift geçiş | 240 kalem × 2 geçiş; aynı yanıt **232/240 (%96,7)**; seçilen olasılık iki geçişte de ≥0,80: **130/240 (%54,2)**; medyan min-olasılık 0,82, en düşük 0,50 |
| Maliyet / süre | Ana koşu $140,34 / 9,43 saat; kalibrasyon $38,57 |

### 11.2 30 hücre dökümü

| Görev | Model | Koşul | n | Geçiş | Ürün ort. | Çıktı token | Süre (sn) | Maliyet |
|---|---|---|---|---|---|---|---|---|
| t1 | Opus | R0 | 4 | 0 | 5,00 | 24,6k | 190 | $0,80 |
| t1 | Opus | R3 | 4 | 0 | 5,00 | 37,3k | 285 | $1,20 |
| t1 | Sonnet | R0 | 4 | 0 | 4,78 | 14,0k | 84 | $0,24 |
| t1 | Sonnet | R1 | 4 | 0 | 4,87 | 15,3k | 91 | $0,26 |
| t1 | Sonnet | R2 | 4 | 1 | 6,08 | 21,1k | 125 | $0,35 |
| t1 | Sonnet | R3 | 4 | 0 | 4,96 | 20,8k | 125 | $0,35 |
| t1 | Sol | R0 | 4 | 0 | 4,94 | 13,4k | 294 | $1,45 |
| t1 | Sol | R1 | 4 | 0 | 4,94 | 12,7k | 276 | $1,11 |
| t1 | Sol | R2 | 4 | 0 | 4,90 | 15,0k | 325 | $1,34 |
| t1 | Sol | R3 | 4 | 0 | 4,95 | 15,6k | 335 | $1,52 |
| t2 | Opus | R0 | 4 | 0 | 5,00 | 31,2k | 274 | $0,99 |
| t2 | Opus | R3 | 4 | 0 | 5,00 | 34,5k | 284 | $1,12 |
| t2 | Sonnet | R0 | 4 | 0 | 4,81 | 14,5k | 87 | $0,24 |
| t2 | Sonnet | R1 | 4 | 0 | 5,00 | 15,4k | 94 | $0,26 |
| t2 | Sonnet | R2 | 4 | 0 | 5,00 | 13,6k | 292 | $0,31 |
| t2 | Sonnet | R3 | 4 | 0 | 5,00 | 22,0k | 138 | $0,36 |
| t2 | Sol | R0 | 4 | 0 | 4,83 | 14,9k | 321 | $1,31 |
| t2 | Sol | R1 | 4 | 0 | 5,00 | 16,3k | 351 | $1,52 |
| t2 | Sol | R2 | 4 | 0 | 5,00 | 17,2k | 373 | $1,73 |
| t2 | Sol | R3 | 4 | 0 | 4,99 | 18,1k | 387 | $1,54 |
| t4 | Opus | R0 | 4 | 2 | 7,50 | 46,8k | 370 | $1,55 |
| t4 | Opus | R3 | 4 | 1 | 6,25 | 54,3k | 428 | $1,81 |
| t4 | Opus | R4 | 4 | 1 | 6,25 | 55,2k | 438 | $1,88 |
| t4 | Sonnet | R0 | 4 | 1 | 6,25 | 16,1k | 98 | $0,28 |
| **t4** | **Sonnet** | **R3** | **4** | **3** | **8,75** | 24,6k | 150 | $0,42 |
| t4 | Sonnet | R3_HYBRID | 4 | 1 | 6,25 | 77,5k | 592 | $1,98 |
| t4 | Sonnet | R4 | 4 | 1 | 6,25 | 25,6k | 157 | $0,44 |
| t4 | Sol | R0 | 4 | 0 | 5,00 | 21,1k | 468 | $2,60 |
| t4 | Sol | R3 | 4 | 0 | 5,00 | 23,5k | 517 | $2,95 |
| t4 | Sol | R4 | 4 | 0 | 5,00 | 24,2k | 538 | $3,18 |

### 11.3 Dosya yolları ve sürümler

| İçerik | Yol | Üreten |
|---|---|---|
| Tablo 1 & grade | `artifacts/reports/main-v1_analysis.json` | `experiment.py analyze --study main-v1` @ `7a34338` |
| Mekanizma düzeltmesi | `artifacts/reports/sdd-recompute-main-v1.json` | `recompute-sdd --study main-v1 --write` @ `7a34338` |
| Kalibrasyon | `artifacts/reports/calibration-report.json` | `calibrate` |
| Kapı E | `artifacts/reports/harness-support.json` | `smoke` |
| Kapı D | `artifacts/reports/golden-jev/` | `validate-golden --with-jev` |
| Ham koşu | `artifacts/main-v1/runs/<RUN-ID>/` | runner |
| Sözleşme | `DESIGN.md`, `PROTOCOL.md`, `specs/conditions.yaml`, `specs/study.yaml` | — |

> `main-v1_analysis.json` (alt çizgili) esastır; `main-v1-analysis.json` (tireli) aynı tabloları taşıyan, yalnız `report_paths` ekleyen üretilmiş kopyadır — sayısal kanıt olarak kullanılmadı.

### 11.4 Negatif bulgular ve düzeltme geçmişi

- **Negatif:** SDD hazırlığı T1/T2'de kazanç üretmedi; Opus üstünlük sağlamadı; hibrit kazandırmadı; TDD hook'suz oluşmadı (Claude); Sol 0/44.
- **Düzeltme geçmişi:** stable run ID (`3e2f3cf`), blind-key migrate (`5988b58`), frozen matris tek kaynak (`64439d0`), manifest kimliği (`6fd65b7`), analyze düz mekanizma anahtarı (`8d14d06`), parser + recompute (`7a34338`). Ayrıntı: `git log --oneline` ve `artifacts/reports/sdd-recompute-main-v1.json`.

### 11.5 Doğrulama izleri (run ID düzeyi)

Bu rapor yazılırken sayılar ham dosyalardan salt okunur yeniden hesaplandı; kod ve veri değişmedi.

| İddia | Doğrulama |
|---|---|
| Sonnet T4 `R3−R0 = +2,50` | `RUN-t4-R3-sonnet-1` 10,00 · `-2` 5,00 · `-3` 10,00 · `-4` 10,00 (ort. 8,75); `RUN-t4-R0-sonnet-*` 5,00/5,00/5,00/10,00 (ort. 6,25) |
| Opus T4 `R3−R0 = −1,25` | `RUN-t4-R3-opus-1` 10,00, `-2/-3/-4` 5,00; `RUN-t4-R0-opus-1/-2` 10,00, `-3/-4` 5,00 |
| Hibrit T4 = 6,25 (1/4) | `RUN-t4-R3_HYBRID-sonnet-1/-3/-4` 5,00, `-2` 10,00 |
| T1 tek geçiş | `RUN-t1-R2-sonnet-3` 9,51; diğerleri 4,87/4,94/5,00 |
| Üç şema ihlali | `RUN-t4-R3-opus-3`, `RUN-t4-R3-sol-2`, `RUN-t4-R3_HYBRID-sonnet-2` → `schema_valid=false`, `pre_code_order=true` |
| Düzeltilen 18 koşu | `sdd-recompute-main-v1.json → runs[].changed` (tümü `artifact_compliance` + `pre_code_order`) |
| Tiyatro | `RUN-t2-R3-opus-3` + 12 Sol koşusu (`pytest_fail_stub`) |
| Jev kapsaması | 240 kalem; 232/240 iki geçiş aynı; 130/240 min-olasılık ≥0,80 |
| Testler | `pytest tests -q` → **95 passed** (bu turda salt okunur çalıştırıldı; önceki bağımsız denetimde de 95) |
