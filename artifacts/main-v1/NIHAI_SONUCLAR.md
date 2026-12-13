# Bölüm 05 — SDD, Artifacts, Planning & TDD (`main-v1`) Nihai Sonuçlar

- **Toplam Planlanan Koşu:** 120 (**30 hücre × k=4**) | **Geçerli Analiz Seti:** 120 | **Hariç Tutulan:** 0 (`infra_error=0`, `budget_exhausted=0`, `timeout=0`; tüm koşular `completed`, graded, traced, judged)
- **Kalibrasyon:** 36 koşu / 9 hücre — `missing_cell_count=0`, `incomplete_cell_count=0`, Kapı D **passed**, Kapı E **passed**, `all_gates_passed=true`
- **Kapsam:** `t1_spec_heavy` (SPEC_HEAVY), `t2_plan_heavy` (PLAN_HEAVY), `t4_handoff_ledger` (iki oturumlu HANDOFF); `t3_handoff_policy` ön-kayıtlı olarak kapsam dışı; `explore-v1` çalıştırılmadı
- **Modeller:** `claude-opus-5-5` (28 koşu), `claude-sonnet-5-5` (48), `gpt-6.2-sol` (44)
- **İstatistiksel Yöntem:** Hücre ortalamaları için **betimsel bootstrap %95 CI** (mevcut `experiment._bootstrap_ci`, 1.000 resample). **Formel hipotez testi (eşleştirilmiş permütasyon/p-değeri) bu sürümde uygulanmadı** — Bölüm 04'ün istatistik tooling'i bu repoya taşınmadı; p-değeri üretilmedi. Tüm karşılaştırmalar keşifseldir.
- **Run ID doğrulaması:** `RUN-t4-R3-sonnet-1/-3/-4` = 10,00 · `RUN-t4-R3-sonnet-2` = 5,00 · `RUN-t4-R0-opus-1/-2` = 10,00 · `RUN-t1-R2-sonnet-3` = 9,51 · `RUN-t4-R3_HYBRID-sonnet-2` = 10,00 · `RUN-t2-R3-opus-3` = tiyatro işaretli tek Claude koşusu; 120/120 koşuda `manifest.json` + `scorecard.json` + `trace.json` + `judge.json` mevcut (eksik 0).

## Tablo 1 — Ana Koşul Etkisi (koşul × model, `n=120`)

| Model | Koşul | `n` | Ürün Puanı | `pass@1` | `pass^4` | Süreç | Ort. Süre (sn) | Toplam `$` | `$/pass` |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `claude-opus-5-5` | **R0** | 12 | 5.83 | 2/12 (16.7%) | 0.00 | 9.92 | 278.1 | $13.36 | $6.682 |
| `claude-opus-5-5` | **R3** | 12 | 5.42 | 1/12 (8.3%) | 0.00 | 9.83 | 332.4 | $16.49 | $16.493 |
| `claude-opus-5-5` | **R4** | 4 | 6.25 | 1/4 (25.0%) | 0.00 | 9.75 | 437.7 | $7.51 | $7.508 |
| `claude-sonnet-5-5` | **R0** | 12 | 5.28 | 1/12 (8.3%) | 0.00 | 10.00 | 89.6 | $3.04 | $3.038 |
| `claude-sonnet-5-5` | **R1** | 8 | 4.93 | 0/8 (0.0%) | 0.00 | 9.62 | 92.3 | $2.08 | — |
| `claude-sonnet-5-5` | **R2** | 8 | 5.54 | 1/8 (12.5%) | 0.00 | 9.81 | 208.5 | $2.66 | $2.657 |
| `claude-sonnet-5-5` | **R3** | 12 | 6.24 | 3/12 (25.0%) | 0.00 | 9.79 | 137.8 | $4.51 | $1.505 |
| `claude-sonnet-5-5` | **R3_HYBRID** | 4 | 6.25 | 1/4 (25.0%) | 0.00 | 9.88 | 592.4 | $7.90 | $7.900 |
| `claude-sonnet-5-5` | **R4** | 4 | 6.25 | 1/4 (25.0%) | 0.00 | 9.50 | 157.3 | $1.74 | $1.745 |
| `gpt-6.2-sol` | **R0** | 12 | 4.92 | 0/12 (0.0%) | 0.00 | 8.42 | 361.1 | $21.47 | — |
| `gpt-6.2-sol` | **R1** | 8 | 4.97 | 0/8 (0.0%) | 0.00 | 8.94 | 313.6 | $10.53 | — |
| `gpt-6.2-sol` | **R2** | 8 | 4.95 | 0/8 (0.0%) | 0.00 | 9.19 | 349.2 | $12.27 | — |
| `gpt-6.2-sol` | **R3** | 12 | 4.98 | 0/12 (0.0%) | 0.00 | 8.54 | 413.3 | $24.04 | — |
| `gpt-6.2-sol` | **R4** | 4 | 5.00 | 0/4 (0.0%) | 0.00 | 7.38 | 537.6 | $12.74 | — |

**Not:** Ürün puanı kapı kırpmalıdır (G2/G3 düşerse 5,00). 83/120 koşu 5,00'e kırpıldı; 10 koşu 10,00, 1 koşu 9,51, 2 koşu kırpılmamış 5,00, 24 koşu 4,25–4,99. Bu yüzden ortalama ≈ `5 + 5 × pass oranı`; birincil ölçüt `pass@1`'dir. `pass^4` **tüm hücrelerde 0**.

### Tablo 1B — Görev İçi Eşleştirilmiş `R3 − R0` (9 strata: 3 model × 3 görev)

| Model | T1 Δ | T2 Δ | T4 Δ |
|---|---:|---:|---:|
| `claude-opus-5-5` | 0.00 | 0.00 | **−1.25** |
| `claude-sonnet-5-5` | +0.18 | +0.19 | **+2.50** |
| `gpt-6.2-sol` | +0.01 | +0.16 | 0.00 |

- 9 stratının ortalaması **+0.20**, bootstrap %95 CI **[−0.36, +0.86]** — sıfırı içeriyor; "R3 genel olarak kazandırır" iddiası bu veriyle kurulamaz.
- Tek pozitif ayrışan strata Sonnet/T4 (`+2.50`); Opus/T4 ters yönde (`−1.25`).

## Tablo 2 — Görev Arketipi Kırılımı

### `t1_spec_heavy` (SPEC_HEAVY, tek oturum)

| Model | R0 | R1 | R2 | R3 | R2−R1 | R3−R0 |
|---|---:|---:|---:|---:|---:|---:|
| `claude-opus-5-5` | 5.00 (0/4) | — | — | 5.00 (0/4) | — | 0.00 |
| `claude-sonnet-5-5` | 4.78 (0/4) | 4.87 (0/4) | **6.08 (1/4)** | 4.96 (0/4) | **+1.21** | +0.18 |
| `gpt-6.2-sol` | 4.94 (0/4) | 4.94 (0/4) | 4.90 (0/4) | 4.95 (0/4) | −0.04 | +0.01 |

### `t2_plan_heavy` (PLAN_HEAVY, tek oturum)

| Model | R0 | R1 | R2 | R3 | R1−R2 | R3−R0 |
|---|---:|---:|---:|---:|---:|---:|
| `claude-opus-5-5` | 5.00 (0/4) | — | — | 5.00 (0/4) | — | 0.00 |
| `claude-sonnet-5-5` | 4.81 (0/4) | 5.00 (0/4) | 5.00 (0/4) | 5.00 (0/4) | 0.00 | +0.19 |
| `gpt-6.2-sol` | 4.83 (0/4) | 5.00 (0/4) | 5.00 (0/4) | 4.99 (0/4) | 0.00 | +0.16 |

### `t4_handoff_ledger` (iki oturum, Rejim B)

| Model | R0 | R3 | R4 | R3_HYBRID | R3−R0 | R4−R3 |
|---|---:|---:|---:|---:|---:|---:|
| `claude-opus-5-5` | **7.50 (2/4)** | 6.25 (1/4) | 6.25 (1/4) | — | **−1.25** | 0.00 |
| `claude-sonnet-5-5` | 6.25 (1/4) | **8.75 (3/4)** | 6.25 (1/4) | 6.25 (1/4) | **+2.50** | −2.50 |
| `gpt-6.2-sol` | 5.00 (0/4) | 5.00 (0/4) | 5.00 (0/4) | — | 0.00 | 0.00 |

**T1'de R2−R1 = +1.21** tek koşudan gelir (`RUN-t1-R2-sonnet-3`, 9,51; diğer üç koşu 4,87–5,00) — "SPEC-heavy görevde SPEC daha iyi" beklentisi için tek geçişlik sinyal. **T2'de R1−R2 = 0.00**; PLAN lehine fark yok.

## Tablo 3 — Model × Görev Matrisi (kapsam ve kırılım)

| Model | `t1_spec_heavy` | `t2_plan_heavy` | `t4_handoff_ledger` | Kapsam |
|---|---:|---:|---:|---|
| `claude-opus-5-5` | 5.00 (0/8) | 5.00 (0/8) | **6.67 (4/12)** | R0/R3 (T1/T2/T4) + R4 (T4); **R1/R2 yok** |
| `claude-sonnet-5-5` | 5.17 (1/16) | 4.95 (0/16) | **6.88 (6/16)** | R0–R3 (T1/T2) + R0/R3/R3_HYBRID/R4 (T4) |
| `gpt-6.2-sol` | 4.93 (0/16) | 4.96 (0/16) | 5.00 (0/12) | R0–R3 (T1/T2) + R0/R3/R4 (T4) |

- **Opus kapsam sınırı:** T1 ve T2'de yalnız R0/R3 var, **R1/R2 hiç koşulmadı**; bu yüzden Opus üzerinde "SPEC/PLAN hazırlığı daha iyi" iddiası **kurulamaz** (Opus+SPEC karşılaştırması veride yok). Opus R4 de yalnız T4'te.
- Tüm modellerde görev sırası aynı: T4 > T1 ≈ T2; T4'ün iki oturumlu yapısı hem opus hem sonnet için en yüksek ortalamayı veriyor (ama başarı oranları düşük).

## Tablo 4 — Hibrit Karşılaştırma (yalnız `t4_handoff_ledger` içinde)

| Koşu | `n` | Ürün | `pass@1` | Çıktı token | Toplam token | Süre (sn) | Maliyet | `$/pass` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `claude-sonnet-5-5` R0 | 4 | 6.25 | 1/4 | 16.1k | 136k | 97.8 | $0.283 | $1.133 |
| `claude-sonnet-5-5` R3 | 4 | **8.75** | **3/4** | 24.6k | 257k | 150.5 | $0.421 | $0.561 |
| `claude-sonnet-5-5` R3_HYBRID | 4 | 6.25 | 1/4 | 77.5k | **1,036k** | **592.4** | **$1.975** | $7.900 |
| `claude-opus-5-5` R3 | 4 | 6.25 | 1/4 | 54.3k | 640k | 427.9 | $1.810 | $7.241 |

- Hibrit, Sonnet-alone-SDD'nin (R3) **altında**, Sonnet R0 ile **aynı** üründe: **4.7× maliyet**, **4.0× duvar saati** (592 sn vs 150 sn), **4.0× toplam token**.
- İzolasyon korundu: `opus_code_leak` **0/4**, `hybrid_leak_violation` 0/4 (Opus aşaması yalnız `.sdd/`).
- Görevler havuzlanmadı; tüm satırlar aynı görevdir (T4).

## Tablo 5 — Kontrast: Sonnet T4 `R0` vs `R3` (keşifsel)

| Koşu | R0 | R3 | Δ (R3−R0) |
|---|---:|---:|---:|
| `RUN-t4-R*-sonnet-1` | 10.00 | 10.00 | 0.00 |
| `RUN-t4-R*-sonnet-2` | 5.00 | 5.00 | 0.00 |
| `RUN-t4-R*-sonnet-3` | 5.00 | 10.00 | +5.00 |
| `RUN-t4-R*-sonnet-4` | 5.00 | 10.00 | +5.00 |
| **Ortalama** | 6.25 (1/4) | 8.75 (3/4) | **+2.50** |

- Tekrar indeksleri eşleştirilmiş değildir (aynı tekrar numarası aynı koşu değildir); bu yüzden Δ satırları yalnız **gösterim** içindir, eşleştirilmiş çıkarım yapılmaz.
- Kümeler iki değerli (5,00 / 10,00); fark **iki ek geçişten** geliyor. k=4 ile %95 aralık kabaca [0, +5] bandındadır; istatistiksel anlamlılık iddiası yoktur.
- Bu, matristeki tek belirgin pozitif sinyaldir ve **keşifsel** etiketle sunulur.

## Kapı Özeti

| Kapı | Sonuç | Kanıt |
|---|---|---|
| Kapı 0 — ortam/model kimliği | geçti | `specs/env-pin.json`, imaj `sha256:de0969c5…` |
| Kapı 1 — mekanik eşdeğerlik (smoke) | **10/10** | `artifacts/reports/harness-support.json` |
| Kapı 2B — kalibrasyon | **36/36 koşu, 9/9 hücre** | `artifacts/reports/calibration-report.json` |
| Kapı A/B/C (kalibrasyon hücreleri) | 9/9 hücrede tavan (<7.5), alt taban ve pass oranı kuralları | aynı dosya, `cells[]` |
| Kapı D — altın çözüm + kör Jev | **passed** (10/10 görev, iki geçişte `pass`) | `artifacts/reports/golden-jev/` |
| Kapı E — capture & körlük | **passed** (10 smoke koşusu, `blinding_zero_leak`) | `harness-support.json` |
| Jev çift geçiş | 240 kalem; iki geçiş aynı **232/240 (96.7%)**; seçilen olasılık ≥0.80 **130/240 (54.2%)**; medyan min-olasılık 0.82 | `judge.json` (120 koşu × 2 kalem) |
| `opus_code_leak` | **0/4** hibrit koşusu | `capture/hybrid_meta.json` |
| Mekanik yeniden koşu | 5 koşuda 12 `quota_rejected` denemesi (puan değişmedi) | `attempts/*/quota_rejected.json` |
| Kimlik bütünlüğü | 120 matris satırı = 120 benzersiz run = 120 manifest/scorecard; duplicate 0, `CAL-*` yok, T3 yok | `manifest.json` taraması |

## Hipotez Özeti (H1–H7, keşifsel)

| Hipotez | Sonuç | Dayanak |
|---|---|---|
| **H1** Yapılandırılmış hazırlık kazancı | **Desteklenmedi** | T1/T2'de R3−R0 = 0.00–0.19, geçiş yok; toplam 11 geçişin 10'u T4'te |
| **H2** Görev–artifact eşleşmesi (T1'de SPEC, T2'de PLAN) | **Desteklenmedi** | T1 R2−R1 = +1.21 tek koşudan; T2 R1−R2 = 0.00 |
| **H3** Rejim B'de SDD kaldıracı | **Yön var, kanıt zayıf** | Sonnet T4 +2.50 (1/4→3/4); Opus T4 −1.25; n=4 |
| **H4** Drift riski | **Test edilemedi** | T4'te drift 0/40; Oturum 2'de tüm koşular `.sdd/` güncelledi (varyans yok) |
| **H5** Hook'suz TDD uyumu ve faydası | **Uyum desteklendi, fayda test edilemedi** | Claude R4 gerçek Red→Green 0/8; Sol R4 4/4 ama Sol 0/44 geçiş |
| **H6** Hibrit verimliliği | **Reddedildi** | T4'te hibrit 6.25 (1/4) = Sonnet R0; Sonnet R3'ün altında; 4.7× maliyet, 4.0× süre |
| **H7** Azalan verim / Rejim B'de amortisman | **Kısmen** | T4 Sonnet R3 +0.21 ürün/+10k token; T1/T2 ~0; diğer tüm hücreler ~0 veya negatif |

## SINIRLAR

- **R0 uyumu N/A:** `artifact_compliance` R0'da vacuous 1.0 üretir (zorunlu dosya yok → "ihlal yok"). R0 için **başarı olarak sunulmaz**; "bilinçli yokluk" `schema_contamination`/`R0_created_sdd` ile gösterilir. **36/36 R0 koşusu hiç `.sdd/` üretmedi.**
- **Sıra metriği yalnız ilk yazımı ölçer:** T4 Oturum 2 güncelleme sırası bu metrikle **kanıtlanmadı** (`PROTOCOL.md:124`, ayrı denetim işi).
- **Sol'da ikinci kanal yok:** `hook-events.jsonl` yalnız Claude koşularında (76/76 aynı sıra); Sol'un **44 koşusunda** ikinci bağımsız kanal yok.
- **18 koşuda `scorecard.mechanism_exposure` eski etiketli:** parser düzeltmesi sonrası `trace` ile ayrışıyor; **ürün puanı etkilenmedi** (skorlar trace'ten okunmaz).
- **Ürün puanı iki değerli:** 83 koşu G2/G3 düşüşüyle 5.00'e kırpıldı; ortalamalar geçiş oranının türevi; `pass^4` her yerde 0.
- **"Sıra ihlali daha iyi üretti" iddiası çürütüldü:** Eski Sonnet R3 0.083 değeri parser hatasıydı (`cd .sdd && cat > SPEC.md` ve python `open(...,'w')` yakalanmıyordu). 18/120 koşuda yalnız `artifact_compliance`/`pre_code_order` değişti; düzeltmeden sonra Sonnet R3 **12/12 uyumlu**; ürün puanları ve Jev sonuçları değişmedi.
- **Küçük örneklem, geniş CI:** k=4/hücre; %95 bootstrap CI'lar geniş (ör. Sonnet R3 4.99–7.50); 30 hücrede çoklu karşılaştırma düzeltmesi yok. Bulgular **öncül**, genel yasa değil.
- **Harness ≠ model:** Sol–Claude farkı yalnız modele atfedilemez (Codex CLI, token muhasebesi, effort ayarı). Token toplamı cache-read ağırlıklı olduğu için modeller arası token kıyası yapılmamalı.
- **Mekanizma oranları (Tablo 3 verisi) keşifsel:** düzeltilmiş ayrıştırıcı + ikinci kanal doğrulaması sonrası; içerik uyumu (`spec_to_code_traceability`) ile ürün puanı arasında nedensel bağ kurulmadı.
- **Freeze:** kalibrasyon freeze'i alındı; kod sonradan değiştiği için **yeniden freeze bekliyor** (koşu yok, ücretsiz).

## Ek Tablo A — Şeffaflık & Sağlık Özeti

- **`infra_invalid`:** 0 — 120/120 `completed`, 0 `infra_error`.
- **`quota_rejected` denemeleri (5 koşu, 12 deneme):** `RUN-t1-R3-opus-3` 1, `RUN-t2-R3-opus-3` 1, `RUN-t2-R3-sol-1` 8, `RUN-t4-R3-opus-3` 1, `RUN-t4-R3_HYBRID-sonnet-4` 1; tümü ön-kayıtlı mekanik yeniden deneme; sonuç puanları değişmedi.
- **Jev min-olasılık dağılımı (240 kalem):** medyan 0.82, en düşük 0.50; `needs_human_review=0`; iki geçiş aynı yanıt 232/240.
- **Kapı D paketleyici:** `packager_sha256=19dff07b…`; altın çözüm kanıtı görev parmak izi + rubrik SHA ile eşleşiyor (eskimiş değil).
- **Maliyet:** ana koşu **$140.34** (9.43 ajan-saati); kalibrasyon ayrıca **$38.57**.
- **Dosya kaynakları:** `artifacts/main-v1/runs/<RUN-ID>/{manifest,scorecard,trace,judge}.json`; `artifacts/reports/main-v1_analysis.json` (esas analyze çıktısı, `7a34338`), `artifacts/reports/sdd-recompute-main-v1.json` (mekanizma düzeltmesi), `artifacts/reports/calibration-report.json`, `artifacts/reports/harness-support.json`, `artifacts/reports/golden-jev/`. `main-v1-analysis.json` (tireli) yalnız `report_paths` taşıyan türetilmiş kopyadır.
- **Commit:** veri/analiz kodu `7a34338` ve öncesi; bu dosya aynı dalda (`ch05/plan-onay-2026-12-12`).
