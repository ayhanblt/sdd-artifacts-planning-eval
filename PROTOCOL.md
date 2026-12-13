# PROTOCOL — AI Setup Günlüğü · Bölüm 05: SDD, Artifacts, Planning & TDD (`sdd-artifacts-planning-eval`)

> **Durum:** Plan onaylandı (12 Aralık 2026); doküman onaylı 120 koşuluk matrise hizalandı. **Freeze ve ana koşu ayrıca Ayhan'ın açık onayına bağlıdır.**  
> **Bağlı Tasarım:** [DESIGN.md](DESIGN.md)  
> **Değişmez Motor:** `github.com/ayhanblt/agent-eval-core@514c384`

---

## 1. Ortam, Model Kimliği ve İmaj Kilidi (Kapı 0)

`agent-eval-core` içindeki freeze işlemi `core`'un kendisini hash'lemediği için, tüm çalışma ortamı `specs/` altındaki hash'lenen `env-pin.json` ile mühürlenir.

### 1.1 `specs/env-pin.json` Şeması
```json
{
  "core_repo": "https://github.com/ayhanblt/agent-eval-core",
  "core_sha": "514c384",
  "uv_lock_sha256": "<sha256_of_uv_lock>",
  "docker_image_tag": "evalcore-base:latest",
  "docker_image_id": "sha256:<exact_image_id>",
  "claude_cli_version": "<output_of_claude_--version_in_image>",
  "codex_cli_version": "<output_of_codex_--version_in_image>",
  "models": {
    "claude_frontier": "claude-opus-5-5",
    "claude_workhorse": "claude-sonnet-5-5",
    "codex_frontier": "gpt-6.2-sol",
    "claude_explore": "claude-haiku-5-5",
    "codex_explore": "gpt-6-luna"
  },
  "default_effort": "medium",
  "jev_version": "1.14.0",
  "pin_revision": "<serbest metin>",
  "frozen": false,
  "frozen_utc": null
}
```

### 1.2 Zorunlu Başlangıç Doğrulaması
`experiment.py` her ön-eleme, kalibrasyon ve ana koşuda şu 5 kontrolü yapar; herhangi biri uyuşmazsa çalıştırma **derhal durdurulur (`exit 2`)**:
1. Kurulu `agent_eval_core` commit SHA `== "514c384"`.
2. Diskteki `uv.lock` SHA-256 `== env-pin.json["uv_lock_sha256"]`.
3. `docker image inspect evalcore-base:latest --format '{{.Id}}'` `== env-pin.json["docker_image_id"]`.
4. `models.codex_frontier` (`gpt-6.2-sol`) ile `models.claude_frontier` / `models.claude_workhorse` kimlikleri CLI tarafından kabul edilmelidir; disclosure modeli (`claude_explore`, `codex_explore`) yalnız `explore-v1` için kullanılır ve freeze sonrası hiçbir model kimliği değiştirilemez.
5. **İmaj Değişmezliği:** Kapı 1 (smoke test), Kapı 2 (kalibrasyon) ve 120 ana koşu arasında `evalcore-base:latest` **asla yeniden derlenmez**.

### 1.3 Gate 0 — Model Kimliği Doğrulama Maddeleri

Kapı 0 geçilmeden hiçbir koşu (smoke dâhil) başlatılmaz. Her madde CLI'den salt okunur doğrulanır:

1. `models.claude_frontier` = `claude-opus-5-5` — Claude Code tarafından kabul edilmeli.
2. `models.claude_workhorse` = `claude-sonnet-5-5` — kabul edilmeli.
3. `models.codex_frontier` = `gpt-6.2-sol` — `codex` CLI kataloğunda bulunmalı.
4. `models.claude_explore` = `claude-haiku-5-5` — yalnız `explore-v1` için.
5. `models.codex_explore` = `gpt-6-luna` — **varyant teyidi:** `gpt-6-luna` seçildi (`gpt-5.6-luna` legacy kabul edilmez). CLI kataloğunda farklı Luna varyantı görünürse koşu başlatılmaz, Ayhan'a sorulur.
6. Tüm modellerde `effort = medium` desteklenmeli (`specs/env-pin.json → default_effort`).
7. `specs/pricing.yaml` içindeki her modelin `price_status: verified_*` olması; `TODO_verify` kalan varsa **freeze kapısında açık madde** olarak raporlanır, maliyet/ROI sütunları o koşu için eksik işaretlenir.

### 1.4 Freeze Sınıflandırması ve `artifacts/` Kuralı

> **Kural:** `artifacts/` elden çıkarılabilir olmalıdır; oradaki her şey silinip yeniden üretilebilir. Üretilemeyen bir şey oraya konmaz.
>
> **İstisna:** `freeze.lock.json` ve `extra_hashes.json` de `artifacts/` altında üretilir ama kaynaktan **yeniden freeze** ile yeniden üretilir. Bu iki dosya silinirse kanıt değil **kilit kaybı** olur; koşu durur (`yeniden freeze gerekli`) ve sessizce devam etmez.

| Sınıf | Neler | Sonuç |
|---|---|---|
| **A — yeni freeze + yeni study sürümü** | `tasks/`, `specs/`, `experiment.py`, `probes/`, `injectors/`, `runners/`, `docker/`; skills/rules/memory/hooks/mcp içinde ajan davranışını etkileyen değişiklikler; bağımlılık/imaj/model değişimi | Eski kanıt korunur; yeni sürüm numarası + yeni `freeze.lock.json` |
| **B — yeni freeze gerekmez** | `DESIGN.md`, `PROTOCOL.md`, `tests/`, `artifacts/` rapor ve log çıktıları, tarihsel arşiv | Serbestçe değişebilir; hash kümesi etkilenmez |
| **C — gri alan** | `experiment.py` içindeki yorum/log/rapor-yolu değişiklikleri | Dosya bütünü hash'landığı için mekanik olarak A. Kural: **veri görülmeden önce kabul, veri görüldükten sonra asla** |

**Koşu kimlikleri (13 Aralık 2026):** `evalcore` matrisi seed ile karıştırıp `CAL-001…` biçiminde sıralı ID verdiği için bir blok eklendiğinde **tüm ID'ler kayıyordu** (mevcut koşu dizinleri başka hücreleri gösteriyordu). Bu yüzden freeze artık `experiment.py freeze` üzerinden yapılır ve ID'ler konumdan bağımsızdır: `CAL-<görev>-<koşul>-<model>-<tekrar>` (ör. `CAL-t4-R0-opus-2`, `RUN-t1-R3-opus-1`). Aynı hücre her zaman aynı ID'yi alır; yeni blok eklemek eski ID'leri değiştirmez (regresyon testi: `test_stable_run_id_survives_new_block`). Koşu satırlarının **tek kaynağı freeze lock'ıdır**: freeze varsa runner `lock.matrix`i (stable ID) kullanır, yoksa `build_matrix` fallback'ine döner ve bunu loglar; iki kaynağı karıştırmak aynı hücreleri ikinci kez koşturuyordu. Yeniden adlandırılan koşularda eski kimlik `manifest.row.legacy_run_id` alanında saklanır (izlenebilirlik); dizin adı, `manifest.run_id`, `manifest.row.run_id`, `judge.run_id` ve `scorecard.run_id` aynı stable ID'dir. Körlük anahtarı da (`blind/blind-key.json`) aynı geçişte migrate edildi: stable ID → eski blind kodu (kodlar değişmedi, `blind-key.prev.json` yedek); `ensure_blind_mapping` mevcut kodları korur. 13 Aralık'ta yanlış hücrelerde koşan 4 slot `artifacts/historical/misrun-20261213/` altına taşındı (silinmedi); kalan 32 koşu dizini hücrelerine göre stable ID'ye yeniden adlandırıldı.

**Enjeksiyon kilidi:** `evalcore.collect_study_hashes` `injectors/` ve `runners/` dizinlerini hash'lemez. Bu iki dizin `artifacts/<study>/extra_hashes.json` ile ayrıca kilitlenir; `smoke`, `calibrate` ve `run` yolları koşu başlamadan bu dosyayı doğrular (aynı hash fonksiyonu hem freeze hem doğrulamada kullanılır). Uyuşmazlıkta koşu **başlatılmaz**: `[FREEZE DRIFT] ... değişen dosyalar`, çıkış kodu `2`. Dosya yoksa "yeniden freeze gerekli" hatası verilir; sessizce geçilmez.

---

## 2. Artifact Sözleşmesi, Çok-Oturumlu & Hibrit Orkestrasyon ve Körlük Koruması

### 2.1 `.sdd/` Artifact Şema Sözleşmesi
Her koşulun izinli ve beklenen dosyaları:
- **`R0`:** `.sdd/` dizini yok.
- **`R1` (`PLAN.md`):** Zorunlu başlıklar: `## Affected Files`, `## Architecture & Data Flow`, `## Implementation Order`, `## Regression Risks`.
- **`R2` (`SPEC.md`):** Zorunlu başlıklar: `## Functional Requirements (FR)`, `## Data & API Contracts`, `## Invariants & Edge-Case Matrix`, `## Acceptance Criteria (AC)`.
- **`R3` & `R4` & `R3_HYBRID`:** `SPEC.md` (`R2` şeması) + `PLAN.md` (`R1` şeması) + `TASKS.md` (her maddede `[ ]` / `[x]` ve ilgili `AC-*` referansı).

### 2.2 Rejim B — İki Oturumlu Context-Reset Orkestrasyonu (`runners/multi_phase.py`)
Rejim B görevlerinde (`T4` aktif; `T3` bu hafta kapsam dışı) **tam bağlam sıfırlaması** şu deterministik adımlarla yürütülür:
1. **Oturum 1:** Sıfır Docker container başlar. Ajan Oturum 1 görev metnini + koşul protokolünü (`R0–R4`) alır ve tamamlar.
2. **Ara Snapshot (`/capture/phase1-snapshot/`):** Oturum 1 bitince container içinde `git status`, `git diff`, `.sdd/` dosyalarının SHA-256 özeti ve Oturum 1 gizli doğrulama skoru (`/capture/phase1-metrics.json`) kaydedilir.
3. **Context Reset:** Oturum 1 ajan süreci sonlandırılır; sohbet geçmişi/session ID tamamen atılır. **Aynı `/workspace` dosya sistemi korunarak** tamamen yeni bir ajan oturumu başlatılır.
4. **Oturum 2:** Yeni ajan yalnızca Oturum 2 değişim/genişletme talebini + aynı koşul protokolünü alır (Oturum 1'de `.sdd/` bırakıldıysa mevcut dosya sisteminden okur).
5. **Birleştirme:** Her iki oturumun token, süre, maliyet ve araç çağrı izleri `/capture/sdd-timeline.jsonl` içinde `phase: 1 | 2` etiketiyle birleştirilir.

### 2.3 `R3_HYBRID` (`Opus Plan → Sonnet Kod`) Orkestrasyonu ve İzolasyon Kapısı (`runners/hybrid_handoff.py`)
`R3_HYBRID` yalnızca **Opus'un `.sdd/` üretip, Sonnet'in kodu yazdığı** temiz devri ölçer:
- **Rejim A (`T1, T2`):**
  1. **Faz A (`claude-opus-5-5`):** Yalnızca kod tabanını okuyup `.sdd/SPEC.md`, `.sdd/PLAN.md`, `.sdd/TASKS.md` dosyalarını üretir. `src/` veya `tests/` altında **hiçbir dosya oluşturmaz/değiştirmez**.
  2. **Mekanik İzolasyon Denetimi:** Faz A bitiminde `git diff --name-only` + untracked dosyalar kontrol edilir. `.sdd/` dışında herhangi bir dosya değişmişse `opus_code_leak = true` işaretlenir ve o dosya değişiklikleri **geri alınmaz**; bunun yerine aşağıdaki §6 mekanik kuralı uygulanır (böylece kontamine veri sessizce analize sızmaz).
  3. **Faz B (`claude-sonnet-5-5`):** Konuşma geçmişi sıfır, aynı workspace ile başlar; `.sdd/` artifact'lerini okuyarak kodu ve testleri uygular.
- **Rejim B (`T4`; `T3` kapsam dışı):** Oturum 1'de `Faz 1A (Opus .sdd/) → Faz 1B (Sonnet kod)` → *Context Reset* → Oturum 2'de `Faz 2A (Opus .sdd/ güncelleme) → Faz 2B (Sonnet kod)` yürütülür. Her iki Opus fazında da `opus_code_leak` denetlenir.
- **Maliyet/Süre Muhasebesi:** `R3_HYBRID`'in toplam maliyeti = `Opus Faz A (+2A)` + `Sonnet Faz B (+2B)` ayrı ayrı kaydedilip toplanır.

### 2.4 Zaman-Damgalı Mekanizma İzi (`/capture/sdd-timeline.jsonl`)
`probes/sdd_probe.py` her koşunun araç çağrı izinden şu olay sırasını deterministik olarak çıkarır:
```json
{
  "seq": 14,
  "utc": "2026-12-08T10:12:03Z",
  "phase": 1,
  "actor_model": "claude-opus-5-5",
  "event_type": "sdd_write|src_edit|test_edit|pytest_run",
  "target": "src/pricing.py",
  "pytest_outcome": "failed_assertion|failed_syntax|passed|null",
  "new_or_modified_tests": true
}
```
Bu iz üzerinden şunlar sıfır-öznel yargıyla hesaplanır:
- `pre_code_order`: İstenen tüm `.sdd/` dosyalarının ilk yazımı, ilk `src_edit` zaman damgasından önce mi?
- `tdd_red_green_verified` (`R4`): İlk `src_edit` öncesinde en az 1 `test_edit` + ardından `pytest_outcome == "failed_assertion"` (gerçek davranış/assertion hatası; `SyntaxError`/`ImportError` sayılmaz) + ardından `src_edit` + `pytest_outcome == "passed"` zinciri oluştu mu?
- `tdd_compliance_theater` (`R4`): `assert False`, `pytest.fail()`, `1 == 2` gibi yapay kırmızı testler veya `src/` modülünü hiç import etmeyen/çağırmayan testler AST analiziyle otomatik işaretlenir.
- `artifact_drift` (Rejim B): Oturum 2'de `src/` değiştiği halde `.sdd/` dosyalarının SHA-256 özeti Oturum 1 sonuyla birebir aynı kaldıysa `artifact_drift = true`.

**Ayrıştırıcı kuralı (13 Aralık 2026 düzeltmesi).** Yazma olayları iki kanaldan çıkarılır: (a) `Write`/`Edit`/`MultiEdit` çağrıları, (b) Bash komutlarındaki gerçek yazmalar — `>`/`>>`, `tee`, `sed -i`, `cp`/`mv` hedefi ve `python - <<EOF` gövdesindeki `open(...,'w')` / `Path(...).write_text`. Göreli hedefler kabuğun o anki dizinine göre çözülür; `cd` koşu boyunca sonraki Bash çağrılarına taşınır ve eksik `.sdd/` öneki bu cwd'den türetilir. `pytest_run` yalnız komut konumunda gerçek bir pytest çağrısı varsa üretilir; heredoc gövdesindeki "pytest" kelimesi veya `cat ... pytest.ini` argümanı pytest koşusu sayılmaz. Sıra `session.jsonl` normalizasyonundan kurulur; `hook-events.jsonl` (`PreToolUse`) ikinci bağımsız kanal olarak aynı yazma sırasını doğrular.

**Sınır (bilinçli).** `pre_code_order` her dosyanın **ilk** yazımını kullanır; Rejim B'de Oturum 2 güncelleme sırası bu metriğe girmez (kısmi sıra ayrı denetim işidir). Sıra `src_edit`'e göre kurulur; test düzenlemeleri TDD zincirinde ayrıca değerlendirilir.

**Düzeltme koşusu (analiz, model çağrısı yok).** Ayrıştırıcı değiştiğinde eski koşuların `trace.json` metrikleri, arşivlenmiş `session.jsonl`'dan `python experiment.py recompute-sdd --study <id> --write` ile yeniden üretilir. Eski `sdd-timeline.jsonl` ve `trace.json` `.prev.<zaman>` olarak saklanır; `scorecard.json` değişmez (yeniden puanlama yapılmaz). Rapor: `artifacts/reports/sdd-recompute-<study>.json` (koşu bazında önce/sonra, hücre oranları ve iki kanalın uyumu).

### 2.5 Hakem (Jev `1.14.0`) Öncesi Körlük Soyma Kapısı (`probes/blinding_filter.py`)
`R1–R4` ve `R3_HYBRID` workspace içinde `.sdd/` dosyaları ürettiğinden, Jev'in koşulu anlamasını veya "doküman yazmış" yanlılığıyla yüksek puan vermesini önlemek zorunludur:
1. Jev paketi oluşturulurken `.sdd/` dizini ve tüm `/capture/` dosyaları `git diff` ve dosya ağacından **tamamen çıkarılır**.
2. Otomatik doğrulama betiği, Jev'e giden pakette `.sdd`, `SPEC.md`, `PLAN.md`, `TASKS.md` geçen dosya sayısının **`0`** olduğunu doğrular (aksi halde hakemlik durur, `exit 3`).
3. Böylece Jev yalnızca üretim kodunu (`src/`), testleri (`tests/`) ve test çıktısını puanlar.

---

## 3. Freeze Öncesi Kapı 1 — Mekanik Eşdeğerlik & Orkestrasyon Smoke Testi

Performansa bakmadan önce tüm mekanik parçaların iki sağlayıcıda da kusursuz çalıştığı **`10` kontrollü smoke koşusuyla** doğrulanır (`smoke-v1`; ana veriye karışmaz):

1. `claude-opus-5-5` × `T2` × `R1, R2, R3, R4` — **4 koşu** (`.sdd/` oluşumu, şema ayrımı, `sdd_probe.py` zaman çizelgesi).
2. `gpt-6.2-sol` × `T2` × `R1, R2, R3, R4` — **4 koşu** (Codex CLI model ID doğrulaması, aynı `.sdd/` ve probe eşdeğerliği).
3. `Rejim B` Context-Reset smoke: `T4` × `R3` — **1 koşu** (Oturum 1 snapshot, sohbet sıfırlama, Oturum 2 aynı workspace).
4. `R3_HYBRID` smoke: `T4` × `R3_HYBRID` — **1 koşu** (Opus Faz A `opus_code_leak == 0` + Sonnet Faz B devralma + Jev körlük filtresi `0` `.sdd/` sızıntısı).

**Geçme Şartı:** `10/10` mekanik doğrulama geçmeden Kapı 2'ye geçilmez; sonuçlar `artifacts/reports/harness-support.json` içine kilitlenir. Capture veya körlük smoke'u eksik olan koşu geçmiş sayılmaz.

---

## 4. Freeze Öncesi Kapı 2 — Kalibrasyon ve Tavan Kuralı

Kalibrasyon yalnız `R0` hücrelerinde ve `k = 4` ile yürütülür; toplam **`36`** koşu. Kalibrasyon verisi ana veriye **katılmaz**.

### 4.1 Kapsam (`calibration-v1`)
- `claude-sonnet-5-5` ve `gpt-6.2-sol`: `T1, T2, T4` × `R0` × `k = 4` → **24 koşu**
- `claude-opus-5-5`: `T1, T2, T4` × `R0` × `k = 4` → **12 koşu**
- `T3` bu hafta kapsam dışıdır.
- **Kapsam sınırı:** Ana matriste Opus `T1`'de yalnız `R0/R3` koşar (8 koşu); `R1/R2` olmadığı için Opus'un spec-heavy üstünlüğüne dair iddia kurulmaz, `T1` Opus dilimi yalnız `R3−R0` farkını ve Full SDD dayanıklılığını verir.
- Altın çözüm kontrolü: her görevde `solution.sh` (Rejim B'de Oturum 1 + Oturum 2 altın çözümleri) çalıştırılır.

### 4.2 Geçme Kapıları (her model × görev hücresinde, `k = 4`)

| Kapı | Ölçüt | Şart |
|---|---|---|
| **Kapı A (Sıkı Tavan)** | `R0` ortalama Ürün Puanı | **`< 7.5`** |
| **Kapı B (Tutarlılık Tavanı)** | `R0` geçme oranı (`≥ 7.0`) | **`≤ 2/4`** (`pass^4 ≤ 0.0625`) |
| **Kapı C (Alt Taban)** | `R0` ortalama Ürün Puanı | **`≥ 3.5`** → bant: `3.5 ≤ skor < 7.5` |
| **Kapı D (Altın Çözüm)** | Referans çözüm | deterministik testlerin **tamamı** geçer + gerçek kör Jev: `complete` **ve** kapıya giren her kalemde `value == "pass"` **ve** iki bağımsız geçişin ikisinde de `choice == "pass"` **ve** `needs_human_review == false`. **Puan eşiği yok.** Kapıya **6 kalem** girer (`t1 x2`, `t2_cli_json_backward_compat`, `t2_modular_dag_state_separation`, `t4_double_entry_and_immutability`, `t4_upcasting_and_snapshot_compat`); yalnız `t3_handoff_policy` kapsam dışı olduğu için onun 2 kalemi bilgi amaçlıdır. |
| **Kapı E (Capture & Körlük)** | Smoke kanıtı | capture ve körlük smoke **eksiksiz** (`0` eksik capture) |

> **Kapı D kalem sayısı:** 4 görev × 2 Jev kalemi = **8 kalem**; kapıya sayılan **6** (`t3_handoff_policy` bu hafta `out_of_scope`, yalnız bilgi amaçlı koşar). "10/10" ifadesi kalem sayısı değil, 0–10 ürün puanı ölçeğinden geliyordu; 12 Aralık 2026 revizyonuyla kaldırıldı.
>
> **Kapı D kalem kapsamı (13 Aralık 2026 — güncel):** Kapıya **6 kalem** girer. 12 Aralık revizyonunda `t2_modular_dag_state_separation` ve `t4_upcasting_and_snapshot_compat` geçici olarak kapı dışına alınmıştı (metinleri görev kapsamıyla uyuşmuyordu ve o günkü kanıt kesik paketle üretilmişti). **13 Aralık: kesik kanıt düzeltildikten sonra yapılan temiz paketli yargılamada iki kalem de iki geçişte de `pass`** (t2_modular skor 0.69, t4_upcasting 1.00) → **iki kalem kapıya geri alındı.** Yalnız `t3_handoff_policy` görev kapsamı dışı olduğundan onun 2 kalemi bilgi amaçlı kalır.
>
> **Tarihsel not (12 Aralık 2026):** Kapıya giren kalemler `t1 x2`, `t2_cli_json_backward_compat`, `t4_double_entry_and_immutability` = **4**. Bilgi amaçlı (kapıya girmez, yalnız raporlanır):
> - `t2_modular_dag_state_separation` — metin görevin ötesinde: “executor ince olmalı / dairesel import yok / busy-wait yok” görev metninde istenmiyor, “cleanly separated” nesnel ölçülemiyor.
> - `t4_upcasting_and_snapshot_compat` — metin görev kapsamının gerisinde: kalem “v1 -> v2” diyor, görev “v1 -> v2 -> v3” ve v1/v2/v3 snapshot uyumu istiyor.
>
> Gerekçe: (a) altın çözüm bu iki kalemin PASS tanımını **karşılıyor** (t2: dag/scheduler/state/store gerçekten kullanılıyor, dairesel import yok, busy-wait yok, geçişler `ALLOWED_TRANSITIONS` içinde; t4: upcast saf, v1 logları değişmiyor, v1 snapshot yükleniyor, geç olayda cache **ve** dosya geçersizleşiyor — bağımsız denetim kanıtı), (b) temiz paketle yapılan ücretli koşuda hakem iki geçişte de `fail` verdi, yani sonuç kod kusuru değil **ölçüm aracı hatası**, (c) rubrik metnini düzeltmek t2/t4 kalibrasyon kanıtını eskitirdi. **“Geçti” değil, “kapıya girmiyor, bilgi amaçlı”**: sonuç bu farkla raporlanır. Rubrik metinleri nesnelleştirildikten sonra bu kalemler gelecek sürümde kapıya geri alınacak.
>
> **Kriter revizyonu 2 (12 Aralık 2026):** İlk revizyondaki **9.5 ürün puanı eşiği kaldırıldı.** Gerekçe: altın çözüm t1'de iki Jev kalemi de `pass` (0.805 ve 0.73) ama ürün puanı 9.45; eşik, hiçbir kalemi `fail` olmayan bir görevi bile kapıdan geçirmiyordu, yani eşik bilgi taşımıyordu. Yeni kriter: Jev `complete` + her kalemde `value == "pass"` + **iki bağımsız geçişte de `choice == "pass"`** (`JudgeItemResult.passes`) + `needs_human_review == false`. `score_fraction` ve `product_score` **yalnız raporlanır**, kapıya etki etmez. Ana veri görülmeden önce pre-register edildi.
> **Eski metin (rev.1):** “… + ürün puanı **≥ 9.5**”. **Yeni metin (rev.2):** puan eşiği yok; kalem bazlı iki geçiş şartı.
>
> **Kriter revizyonu 1 (12 Aralık 2026):** Jev olasılıksal skor üretiyor (altın çözümde gözlenen kalem skorları 0.53–1.0); "her kalemde `score_fraction == 1.0` **ve** `product_score == 10.0`" şartı pratikte geçilemiyordu. Gerekçe: ölçüm aracının doğası gereği 1.0'a kilitlenmek kapıyı bilgi taşımaz hâle getiriyordu. Yeni kriter **ana veri görülmeden önce** pre-register edildi (kalibrasyon/ana koşu başlamadı). O revizyonda eşik `GATE_D_PRODUCT_SCORE_MIN = 9.5` olarak eklenmişti; **rev.2 ile kaldırıldı** (yukarıdaki revizyon 2 notu).
> **Eski metin:** “deterministik testler + gerçek kör Jev **10/10**”.
> **Yeni metin:** “deterministik testlerin tamamı + Jev `complete` + tüm kalemler `pass` + `needs_human_review=false` + ürün puanı **≥ 9.5**”.
>
> **Kanıt yolları:** `specs/` yalnız girdidir, üretilen raporlar `artifacts/reports/` altına yazılır (freeze hash'i `specs/` ağacını kapsar). Kapı D kanıtı `artifacts/reports/golden-jev/<task>.json` (`validate-golden --with-jev`, gerçek kör Jev; dosya görev parmak izi + rubrik SHA-256 taşır, görev/rubrik değişirse kanıt **eskimiş** sayılır); Kapı E kanıtı `artifacts/reports/harness-support.json` (10/10 smoke, her koşuda `blinding_zero_leak` dâhil). Kanıt dosyası yoksa veya farklı study'ye aitse kapı **geçmez**; `experiment.py` bu durumda `all_gates_passed=false` yazar. Matris tamlığı zorunludur: beklenen hücre listesi `specs/study.yaml → calibration-v1`'den üretilir, her hücrede `n == k` (4) olmalıdır; eksik hücre/tekrar "kanıt eksik" işaretlenir.

### 4.3 Tavan Kuralı (12 Aralık 2026 düzeltmesi — aynen uygulanır)

> Bir hücrenin ilk `R0` koşusu **`> 7.50`** ise o görevin kalan kalibrasyonu ve ilgili ana blokları **bütün modeller için** beklemeye alınır; görev düşürülmez, eksik hücre başka koşuyla doldurulmaz, modele özel muafiyet yok. Önce bağımsız inceleme sırasıyla veri sızıntısı, zayıf bağımsız/gizli testler, golden ve grader/Jev puanlama kusuru, capture ve izolasyon açığı arar. Kusur varsa görev zorlaştırılmaz, kök neden düzeltilir ve etkilenen kanıt geçersiz işaretlenir. Görev gerçekten kolaysa gizli tuzak eklemeden, belgelenmiş beklenen davranışa bağlı anlamlı çapraz kurallarla zorlaştırılır; görev ve etkilenen protokol/grader dosyaları için yeni sürüm numarası ve gerekçe kaydedilir. Yeni sürümde o görevi kullanan Sonnet, Sol ve Opus hücrelerinin tamamı yeniden kalibre edilir; eski ve yeni sürüm verileri birleştirilmez. `120`, kapılar geçildikten sonra çalıştırılacak matristir; **otomatik koşu yetkisi değildir**.

> **Freeze Kuralı:** Tüm kapılar geçtikten sonra `tasks/`, `specs/`, `injectors/`, `runners/`, `probes/` hash'lenip dondurulur. Freeze sonrası görev veya rubrikte **tek satır değişiklik yapılamaz**. Freeze ve ana koşu Ayhan'ın **açık onayına** bağlıdır.

---

### 4.4 Bilinen Sınırlamalar — Kanıt Geçerliliği (12 Aralık 2026)

Bu iki madde **sonucu değil, kanıtın geçerlilik sınırını** anlatır. İkisi de bilinçli kabul edildi.

1. **t4 Jev kalem metni görev kapsamının gerisinde.** `t4_upcasting_and_snapshot_compat` kalemi
   “**v1 → v2** upcasting” diyor; görev (`prompt_p2.md §6`) ise **v1 → v2 → v3** ve
   `SnapshotStore.load_snapshot` için **v1/v2/v3** uyumu istiyor. Rubrik metni, rubrik parmak
   izini (ve dolayısıyla t4'ün 12 kalibrasyon koşusunun geçerliliğini) korumak için
   **düzeltilmedi**. Sonuç: t4 Jev puanı bu ifade farkıyla üretildi; kalem v3 kısmını sormadığı
   için t4 üzerindeki Jev duyarlılığı v2 düzeyiyle sınırlıdır. Deterministik gizli testler v3
   yolunu ayrıca ölçer. Bu fark makalede açıkça yazılır.
2. **Gizli deterministik testler mimari kablolamayı değil davranışı ölçer.** Altın çözümde
   t2'de durum makinesi (`state.py`) ve t4'te snapshot katmanı (`snapshots.py`) yazılmış ama
   kullanılmıyordu; deterministik testler bunu **geçirdi**. Boşluk ilk kez kör Jev ile yakalandı.
   Bu, “testler geçti” ile “mimari iddia kablolandı” arasındaki farkın kanıtıdır ve makalede ayrı
   bulgu olarak yazılacaktır. Kablolama sonrası bu iki modül gerçekten kullanılıyor (t2: 10 geçiş
   kapısı; t4: `save_snapshot`/`load_snapshot`/`invalidate_since` çağrıları).
3. **Jev agregasyonu ile geçişler çelişebilir.** Toplanmış `value` ile iki bağımsız geçişin
   `choice` değerleri ayrışabilir: t3 kanıtında kalem `value="partial"` iken iki geçiş de `pass`
   idi. Kriter hem `value` hem iki geçişi istediği için böyle bir kalem **reddedilir**. T3 bu hafta
   bilgi amaçlı (`out_of_scope`) olduğu için sonuç etkilenmez; mekanizma bilinçli ve muhafazakâr
   bir tercihtir, ayrışma makalede not edilir.


## 5. Freeze Öncesi Bağımsız Yanlılık Denetimi

Claude ve OpenAI modelleri denek olduğu için, freeze öncesi görev metinleri, `.sdd/` şemaları ve Jev rubrikleri bağımsız bir denetçi/üçüncü sağlayıcı tarafından şu 5 maddede incelenir ve `specs/bias-audit-signoff.md` olarak kaydedilir:
1. Görev ve `.sdd/` talimatlarında Claude'a veya Codex'e özgü araç/komut jargonunun bulunmaması.
2. Tüm görevlerde `R0–R4` arası **%100 bilgi eşitliği** (gizli ipucu veya ek gereksinim sızıntısı olmaması).
3. Jev rubriğinin kod kalitesi ve doğruluğa odaklanması; yorum/doküman stiline veya belirli bir modelin kodlama üslubuna örtük ödül vermemesi.
4. `R3_HYBRID` Faz A talimatının Opus'u yalnızca `.sdd/` ile sınırlandırıp gizli kod parçacığı üretmesini teşvik etmemesi.
5. `R4` TDD talimatının hook'suz olarak açık, adil ve iki sağlayıcıda da özdeş anlaşılır olması.

---

## 6. Mekanik Hariç Tutma & Yeniden Çalıştırma Kuralları (Ön-Kayıtlı)

Sonuç verileri görüldükten sonra öznel hariç tutma **yasaktır**. Yalnızca aşağıdaki mekanik altyapı hataları otomatik tespit edilir ve **en fazla 2 kez yeniden çalıştırılır**; 2 deneme sonunda hâlâ altyapı hatası verirse koşu `excluded_infra` olarak işaretlenir ve raporda şeffafça listelenir:

| Kod | Mekanik Tetikleyici | İşlem |
|---|---|---|
| `INFRA_AUTH_QUOTA` | HTTP 401/403/429, OAuth oturum düşmesi veya sağlayıcı kota kesintisi | Bekleme sonrası yeniden çalıştır (en fazla 2x). |
| `INFRA_CONTAINER` | Docker başlatma/mount hatası, OOMKill, ağ kesintisi (HTTP 502/503/504) | Yeniden çalıştır (en fazla 2x). |
| `INFRA_TIMEOUT_ZERO_PROGRESS` | İlk 60 saniyede 0 araç çağrısı ile asılı kalma | Yeniden çalıştır (en fazla 2x). |
| `INFRA_BLINDING_BREACH` | Jev paketinde `.sdd/` dosyası sızıntısı (`blinding_filter.py` `exit 3`) | Filtreyi onarıp yalnızca hakemliği yeniden çalıştır (ajan koşusu korunur). |
| `HYBRID_OPUS_CODE_LEAK` | `R3_HYBRID` Faz A'da Opus'un `src/` veya `tests/`'i değiştirmesi | **Hariç tutulmaz — protokole aykırılık olarak kaydedilir:** Faz A çıktısı sıfırlanıp 1 kez yeniden çalıştırılır; 2. kez tekrar ederse koşu `hybrid_leak_violation=true` etiketiyle ayrı raporlanır (ana hibrit ortalamasından yalnızca bu mekanik bayrakla ayrılır ve ihlal oranı açıkça bildirilir). |

**Asla Hariç Tutulmayacak Durumlar (Gerçek Bulgudur):**
- Ajanın `.sdd/` dosyasını yazmaması veya yanlış şemada yazması (`artifact_compliance=false`),
- `R4`'te TDD'ye uymaması veya `compliance_theater` yapması,
- Rejim B Oturum 2'de `.sdd/`'yi güncellemeyip bayat bırakması (`artifact_drift=true`),
- Ajanın görev içi süre/tur bütçesini doldurup yarım bırakması.

---

## 7. Çalıştırma Topolojisi ve Operasyonel Plan

- **İki Sağlayıcı Paralel Worker:**
  - Worker 1 (Claude Code): `workers=1` sıralı (OAuth güvenli) — **`76`** ana koşu (`44` Sonnet + `28` Opus + `4` hibrit).
  - Worker 2 (Codex CLI): `workers=1` sıralı — **`44`** ana koşu (`gpt-6.2-sol`).
- **Koşu Sırası (Dengeli Karıştırma):** Her sağlayıcı içinde koşullar rastgele/döngüsel sırayla (`R0, R1, R2, R3, R4` blokları dengeli) çalıştırılır; böylece günün saatine bağlı olası API gecikmesi tek bir koşula yığılmaz.
- **Ortam & Süreklilik:** Her koşu sıfır Docker container (`evalcore-base:latest`), lokal `caffeinate -i tmux` + `--active-window`. Opus'un daha yüksek OAuth kullanım ağırlığı nedeniyle Claude worker'ında her koşu arası güvenli pacing aralığı uygulanır.
- **Bütçe Kontrol Noktaları:** Her `40` ana koşuda bir otomatik bütünlük kontrolü (0 kayıp log, 0 `env-pin` sapması, `excluded_infra < %5`).

---

## 8. Ön-Kayıtlı Analiz Planı

Freeze sonrası yalnızca aşağıdaki ön-kayıtlı tablolar ve analizler birincil bulgu olarak sunulur (ek keşifsel gözlemler makalede açıkça *"Keşifsel (Exploratory)"* etiketiyle ayrılır):

1. **Tablo 1 — Ana Performans Özeti (Blok 1 & 2):** `claude-sonnet-5-5` ve `gpt-6.2-sol` için `R0–R4` bazında ortalama Ürün Puanı (± SD / %95 bootstrap CI), `pass@1`, `pass^4`, `G1/G2/G3` geçme oranları ve `process_score`.
2. **Tablo 2 — Görev Rejimi × Yöntem Etkileşimi (`H2`, `H3`):**
   - `T1` (`SPEC_HEAVY`) vs `T2` (`PLAN_HEAVY`): `R1 (Plan)` vs `R2 (Spec)` farkı.
   - Rejim A (Tek Oturum: `T1, T2`) vs Rejim B (2 Oturum Handoff: `T4`; `T3` bu hafta kapsam dışı): `Δ(R3 − R0)` karşılaştırması + Oturum 1→2 regresyon oranları. Opus `T1`'de yalnız `R0/R3` koştuğu için bu karşılaştırma hücre-bazlı raporlanır; `T1` Opus dilimi yalnız `R3−R0` farkını verir.
3. **Tablo 3 — Mekanizma Katmanı & Uyum Gerçeği (`H4`, `H5`):**
   - Oranlar §2.4'teki düzeltilmiş ayrıştırıcıyla üretilen `sdd-timeline.jsonl`'dan gelir (`recompute-sdd`); hücre tablosunda `mechanism_n` kaç koşuda mekanizma izi bulunduğunu gösterir, izi olmayan hücrede oran `null` yazılır (0.0 ile karıştırılmaz).
   - `artifact_compliance`, `pre_code_order`, `schema_contamination` (`R0–R4`).
   - Rejim B'de `artifact_drift` oranı ve drift olan vs. olmayan koşuların Ürün Puanı farkı.
   - `R4` (Hook'suz TDD): `tdd_red_green_verified` vs `tdd_compliance_theater` oranları + gerçek TDD uygulanan vs. uygulanmayan alt-grup Ürün Puanı / `pass^4` farkı (Bölüm 02 `0/8` ve Bölüm 04 `T4` hook bulgusuyla yan yana kıyaslama).
4. **Tablo 4 — Model mi, Süreç mi, Hibrit mi? (`H6` — Blok 3 Üçgeni):**
   - `Sonnet R0` vs `Sonnet R3` vs `Sol R0` vs `Sol R3` vs **`R3_HYBRID (Opus Plan → Sonnet Kod)`** vs `Opus R0` vs `Opus R3` (Opus `T1`'de yalnız `R0/R3`, `T2/T4` hücreleriyle sınırlı): Ürün Puanı, `pass^4`, toplam token, duvar saati (dk), tahmini maliyet (`$`) ve **Pareto verimlilik cephesi**.
5. **Tablo 5 — Verimlilik ve ROI Eşiği (`H7`):**
   - Her koşul için `ΔProduct Score / +10k token` ve `Δpass^4 / +dakika` — Rejim A'da *over-engineering* sınırı vs. Rejim B'de geri ödeme eşiği.
6. **Ek Tablo — Şeffaflık & Hariç Tutma Dökümü:** Tüm `excluded_infra`, yeniden çalıştırma sayıları, `opus_code_leak` kayıtları ve Jev çift-geçiş hakem uyumu (`min_prob ≥ 0.80` kapsama oranı).

### Yayın & Tekrarlanabilirlik Checklist'i
- [ ] `specs/env-pin.json` ve `specs/bias-audit-signoff.md` girdi olarak; `artifacts/reports/harness-support.json`, `artifacts/reports/calibration-report.json`, `artifacts/reports/golden-jev/` çıktı olarak eksiksiz.
- [ ] Tüm ham izler (`.jsonl`), `.sdd/` artifact arşivleri ve Jev puanları açık kaynak repoda.
- [ ] TR + EN makalelerde **Çıkar Beyanı**, **Kısıtlar** (saf Python kapsamı, 2 sağlayıcı, hook'suz TDD) ve Bölüm 01–05 sentez tablosu yer alır.
