# PROTOCOL — AI Setup Günlüğü · Bölüm 05: SDD, Artifacts, Planning & TDD (`sdd-artifacts-planning-eval`)

> **Durum:** Onaylandı (Yeni Repo Kurulumu & Freeze'e Hazır)  
> **Bağlı Tasarım:** [part05_DESIGN.md](file:///Users/ayhanblt/.gemini/antigravity/brain/00a42c35-1f38-4efb-9660-875eac3d2ddc/part05_DESIGN.md)  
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
    "codex_frontier": "<exact_gpt_6_2_model_id_verified_in_cli>"
  },
  "jev_version": "1.14.0",
  "frozen_utc": "<ISO-8601>"
}
```

### 1.2 Zorunlu Başlangıç Doğrulaması
`experiment.py` her ön-eleme, kalibrasyon ve ana koşuda şu 5 kontrolü yapar; herhangi biri uyuşmazsa çalıştırma **derhal durdurulur (`exit 2`)**:
1. Kurulu `agent_eval_core` commit SHA `== "514c384"`.
2. Diskteki `uv.lock` SHA-256 `== env-pin.json["uv_lock_sha256"]`.
3. `docker image inspect evalcore-base:latest --format '{{.Id}}'` `== env-pin.json["docker_image_id"]`.
4. `models.codex_frontier` (GPT-6.2) ve Claude model kimliklerinin CLI tarafından kabul edildiği Gate 1'de doğrulanmıştır ve freeze sonrası değiştirilemez.
5. **İmaj Değişmezliği:** Kapı 1 (smoke test), Kapı 2 (ön-eleme + kalibrasyon) ve 208 ana koşu arasında `evalcore-base:latest` **asla yeniden derlenmez**.

---

## 2. Artifact Sözleşmesi, Çok-Oturumlu & Hibrit Orkestrasyon ve Körlük Koruması

### 2.1 `.sdd/` Artifact Şema Sözleşmesi
Her koşulun izinli ve beklenen dosyaları:
- **`R0`:** `.sdd/` dizini yok.
- **`R1` (`PLAN.md`):** Zorunlu başlıklar: `## Affected Files`, `## Architecture & Data Flow`, `## Implementation Order`, `## Regression Risks`.
- **`R2` (`SPEC.md`):** Zorunlu başlıklar: `## Functional Requirements (FR)`, `## Data & API Contracts`, `## Invariants & Edge-Case Matrix`, `## Acceptance Criteria (AC)`.
- **`R3` & `R4` & `R3_HYBRID`:** `SPEC.md` (`R2` şeması) + `PLAN.md` (`R1` şeması) + `TASKS.md` (her maddede `[ ]` / `[x]` ve ilgili `AC-*` referansı).

### 2.2 Rejim B — İki Oturumlu Context-Reset Orkestrasyonu (`runners/multi_phase.py`)
`T3` ve `T4` görevlerinde **tam bağlam sıfırlaması** şu deterministik adımlarla yürütülür:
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
- **Rejim B (`T3, T4`):** Oturum 1'de `Faz 1A (Opus .sdd/) → Faz 1B (Sonnet kod)` → *Context Reset* → Oturum 2'de `Faz 2A (Opus .sdd/ güncelleme) → Faz 2B (Sonnet kod)` yürütülür. Her iki Opus fazında da `opus_code_leak` denetlenir.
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

### 2.5 Hakem (Jev `1.14.0`) Öncesi Körlük Soyma Kapısı (`probes/blinding_filter.py`)
`R1–R4` ve `R3_HYBRID` workspace içinde `.sdd/` dosyaları ürettiğinden, Jev'in koşulu anlamasını veya "doküman yazmış" yanlılığıyla yüksek puan vermesini önlemek zorunludur:
1. Jev paketi oluşturulurken `.sdd/` dizini ve tüm `/capture/` dosyaları `git diff` ve dosya ağacından **tamamen çıkarılır**.
2. Otomatik doğrulama betiği, Jev'e giden pakette `.sdd`, `SPEC.md`, `PLAN.md`, `TASKS.md` geçen dosya sayısının **`0`** olduğunu doğrular (aksi halde hakemlik durur, `exit 3`).
3. Böylece Jev yalnızca üretim kodunu (`src/`), testleri (`tests/`) ve test çıktısını puanlar.

---

## 3. Freeze Öncesi Kapı 1 — Mekanik Eşdeğerlik & Orkestrasyon Smoke Testi

Performansa bakmadan önce tüm mekanik parçaların iki sağlayıcıda da kusursuz çalıştığı **`10` kontrollü smoke koşusuyla** doğrulanır:
1. `claude-opus-5-5` × `R1`, `R2`, `R3`, `R4` (4 koşu — `.sdd/` oluşumu, şema ayrımı, `sdd_probe.py` zaman çizelgesi).
2. `gpt-6.2` × `R1`, `R2`, `R3`, `R4` (4 koşu — CLI model ID doğrulaması, aynı `.sdd/` ve probe eşdeğerliği).
3. `Rejim B` Context-Reset smoke (1 koşu — Oturum 1 snapshot, sohbet sıfırlama, Oturum 2 aynı workspace).
4. `R3_HYBRID` smoke (1 koşu — Opus Faz A `opus_code_leak == 0` + Sonnet Faz B devralma + Jev körlük filtresi `0` `.sdd/` sızıntısı).

**Geçme Şartı:** `10/10` mekanik doğrulama geçmeden Kapı 2'ye geçilmez; sonuçlar `specs/harness-support.json` içine kilitlenir.

---

## 4. Freeze Öncesi Kapı 2 — İki Kademeli Sıkı Kalibrasyon (Tavan `< 7.5`)

Bölüm 03 ve 04'teki 3–4 turluk kalibrasyon kaybını önlemek için **iki kademeli süzgeç** ve **`< 7.5` sıkı tavan bandı** uygulanır.

### 4.1 Kademe 2A — Ucuz `k = 1` Ön-Eleme (`8` Koşu)
- Modeller: `claude-opus-5-5` ve `gpt-6.2`.
- Kapsam: `T1–T4` × `R0` × `k = 1` (**8 koşu**).
- **Kural:** Herhangi bir görevde herhangi bir frontier model **`> 7.5`** alırsa resmi `k = 4` kalibrasyona **hiç geçilmez**; görevin çapraz-kural etkileşim matrisi veya Oturum 2 değişim yoğunluğu artırılarak yalnızca o görev yeniden `k = 1` test edilir.

### 4.2 Kademe 2B — Resmi Sağlayıcı-Ayrık Kalibrasyon (`32` + `4` Koşu)
- Modeller: `claude-opus-5-5` (`16` koşu) ve `gpt-6.2` (`16` koşu) — **asla tek ortalamada havuzlanmaz**.
- Kapsam: `T1–T4` × `R0` × `k = 4` (**32 koşu**).
- Ek güvenlik kontrolü: `claude-sonnet-5-5` × `T1–T4` × `R0` × `k = 1` (**4 koşu**, Blok 3 için alt taban doğrulaması).
- Altın Çözüm Kontrolü: Her görevde `solution.sh` (Rejim B'de Oturum 1 + Oturum 2 altın çözümleri) çalıştırılır.

### 4.3 Zorunlu Kalibrasyon Geçme Kapıları (4'ü Birden Şart)

| Kapı | Ölçüt | `claude-opus-5-5` (`k=4`) | `gpt-6.2` (`k=4`) | `claude-sonnet-5-5` (`k=1`) |
|---|---|---|---|---|
| **Kapı A (Sıkı Tavan)** | `R0` ortalama Ürün Puanı | **`< 7.5`** *(tatlı nokta: 5.0–7.2)* | **`< 7.5`** *(tatlı nokta: 5.0–7.2)* | `< 7.5` |
| **Kapı B (Tutarlılık Tavanı)** | `R0` geçme oranı (`≥ 7.0`) | **`≤ 2/4` (`≤ %50`, `pass^4 ≤ 0.0625`)** | **`≤ 2/4` (`≤ %50`, `pass^4 ≤ 0.0625`)** | — |
| **Kapı C (Alt Taban)** | `R0` ortalama Ürün Puanı | **`≥ 3.5`** | **`≥ 3.5`** | **`≥ 2.5`** |
| **Kapı D (Altın Çözüm)** | Referans çözüm skoru | Tüm gizli testler + Jev rubriği **`10.0 / 10.0`** | *(ortak)* | *(ortak)* |

> **Freeze Kuralı:** Tüm kapılar geçtikten sonra `tasks/`, `specs/`, `injectors/`, `runners/`, `probes/` hash'lenip dondurulur. Freeze sonrası görev veya rubrikte **tek satır değişiklik yapılamaz**.

---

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
  - Worker 1 (Claude Code): `workers=1` sıralı (OAuth güvenli) — `128` ana koşu (`80` Opus + `32` Sonnet + `16` Hybrid).
  - Worker 2 (Codex CLI): `workers=1` sıralı — `80` ana koşu (`gpt-6.2`).
- **Koşu Sırası (Dengeli Karıştırma):** Her sağlayıcı içinde koşullar rastgele/döngüsel sırayla (`R0, R1, R2, R3, R4` blokları dengeli) çalıştırılır; böylece günün saatine bağlı olası API gecikmesi tek bir koşula yığılmaz.
- **Ortam & Süreklilik:** Her koşu sıfır Docker container (`evalcore-base:latest`), lokal `caffeinate -i tmux` + `--active-window`. Opus'un daha yüksek OAuth kullanım ağırlığı nedeniyle Claude worker'ında her koşu arası güvenli pacing aralığı uygulanır.
- **Bütçe Kontrol Noktaları:** Her `40` ana koşuda bir otomatik bütünlük kontrolü (0 kayıp log, 0 `env-pin` sapması, `excluded_infra < %5`).

---

## 8. Ön-Kayıtlı Analiz Planı

Freeze sonrası yalnızca aşağıdaki ön-kayıtlı tablolar ve analizler birincil bulgu olarak sunulur (ek keşifsel gözlemler makalede açıkça *"Keşifsel (Exploratory)"* etiketiyle ayrılır):

1. **Tablo 1 — Ana Performans Özeti (Blok 1 & 2 Frontier):** `claude-opus-5-5` ve `gpt-6.2` için `R0–R4` bazında ortalama Ürün Puanı (± SD / %95 bootstrap CI), `pass@1`, `pass^4`, `G1/G2/G3` geçme oranları ve `process_score`.
2. **Tablo 2 — Görev Rejimi × Yöntem Etkileşimi (`H2`, `H3`):**
   - `T1` (`SPEC_HEAVY`) vs `T2` (`PLAN_HEAVY`): `R1 (Plan)` vs `R2 (Spec)` farkı.
   - Rejim A (Tek Oturum: `T1, T2`) vs Rejim B (2 Oturum Handoff: `T3, T4`): `Δ(R3 − R0)` karşılaştırması + Oturum 1→2 regresyon oranları.
3. **Tablo 3 — Mekanizma Katmanı & Uyum Gerçeği (`H4`, `H5`):**
   - `artifact_compliance`, `pre_code_order`, `schema_contamination` (`R0–R4`).
   - Rejim B'de `artifact_drift` oranı ve drift olan vs. olmayan koşuların Ürün Puanı farkı.
   - `R4` (Hook'suz TDD): `tdd_red_green_verified` vs `tdd_compliance_theater` oranları + gerçek TDD uygulanan vs. uygulanmayan alt-grup Ürün Puanı / `pass^4` farkı (Bölüm 02 `0/8` ve Bölüm 04 `T4` hook bulgusuyla yan yana kıyaslama).
4. **Tablo 4 — Model mi, Süreç mi, Hibrit mi? (`H6` — Blok 3 Üçgeni):**
   - `Sonnet R0` vs `Sonnet R3` vs **`R3_HYBRID (Opus Plan → Sonnet Kod)`** vs `Opus R0` vs `Opus R3`: Ürün Puanı, `pass^4`, toplam token, duvar saati (dk), tahmini maliyet (`$`) ve **Pareto verimlilik cephesi**.
5. **Tablo 5 — Verimlilik ve ROI Eşiği (`H7`):**
   - Her koşul için `ΔProduct Score / +10k token` ve `Δpass^4 / +dakika` — Rejim A'da *over-engineering* sınırı vs. Rejim B'de geri ödeme eşiği.
6. **Ek Tablo — Şeffaflık & Hariç Tutma Dökümü:** Tüm `excluded_infra`, yeniden çalıştırma sayıları, `opus_code_leak` kayıtları ve Jev çift-geçiş hakem uyumu (`min_prob ≥ 0.80` kapsama oranı).

### Yayın & Tekrarlanabilirlik Checklist'i
- [ ] `specs/env-pin.json`, `specs/harness-support.json`, `specs/calibration-report.json`, `specs/bias-audit-signoff.md` repoda eksiksiz.
- [ ] Tüm ham izler (`.jsonl`), `.sdd/` artifact arşivleri ve Jev puanları açık kaynak repoda.
- [ ] TR + EN makalelerde **Çıkar Beyanı**, **Kısıtlar** (saf Python kapsamı, 2 sağlayıcı, hook'suz TDD) ve Bölüm 01–05 sentez tablosu yer alır.
