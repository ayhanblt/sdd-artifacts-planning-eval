# DESIGN — AI Setup Günlüğü · Bölüm 05: SDD, Artifacts, Planning & TDD (`sdd-artifacts-planning-eval`)

> **Durum:** Plan onaylandı (12 Aralık 2026); dokümanlar onaylı matrise hizalanıyor. **Freeze ve ana koşu ayrıca Ayhan'ın açık onayına bağlıdır; 120 koşu otomatik koşu yetkisi değildir.**  
> **Ortak Motor Kilidi:** `github.com/ayhanblt/agent-eval-core@514c384` *(değiştirilmez)*  
> **Seri Konumu:** 01 Subagents (52) → 02 Skills (216) → 03 Context/Rules/Memory (272) → 04 Hooks & Guardrails (288) → **05 SDD, Artifacts, Planning & TDD (120 ana + 36 kalibrasyon)** → 06 MCP & Tool Integrations

---

## 1. Bilimsel Gerekçe ve Önceki Bölümlerle Köprü

AI kodlama ajanlarıyla yazılım geliştirirken yalnızca *çalışma anında* neyi engellediğimiz değil, **kod yazmaya başlamadan önce düşünme ve tasarım sürecini nasıl yapılandırdığımız** da sonucu belirler. Pratikte geliştiriciler "Plan Mode", "Spec-Driven Development (SDD)", `SPEC.md / PLAN.md / TASKS.md` artifact zincirleri ve "önce test (TDD)" akışlarını yaygın biçimde kullanıyor; ancak bu yaklaşımların hangisinin hangi görev tipinde gerçekten kalite kazandırdığı ve hangisinin yalnızca token/süre yakan *over-engineering* olduğu konusunda kontrollü, kör değerlendirmeli ampirik kanıt eksik.

Bu çalışma, serinin önceki bölümlerindeki bulguları doğrudan bir sonraki katmana taşır:
- **Bölüm 02 (`skill-eval`) Köprüsü:** Disiplin skill'i `test-driven-development` (`G4`) **`0/8`** kez kendiliğinden çağrıldı. *Soru:* Full SDD (`SPEC + PLAN + TASKS`) çatısı kurulduğunda ajanlar hook zorlaması olmadan gerçek TDD'ye (`Red → Green`) uyuyor mu, yoksa yine *uyum tiyatrosuna* mı düşüyor?
- **Bölüm 03 (`context-rules-memory-eval`) Köprüsü:** Bayat bağlam/hafıza dosyaları ajanı yanlış yönlendirdi. *Soru:* Oturum 1'de üretilen `.sdd/` artifact'leri Oturum 2'de (bağlam sıfırlaması / handoff sonrası) fayda mı sağlar, yoksa güncellenmediğinde **artifact drift** (kendi ürettiği bayat spec tuzağı) mı doğurur?
- **Bölüm 04 (`hooks-guardrails-eval`) Köprüsü:** Bölüm 04 *çalışma anındaki (runtime)* deterministik denetimi test etti. Bölüm 05 ise **kod-öncesi (front-loaded) yapılandırmanın** etkisini hook karıştırmadan izole eder.

### Ekolojik Geçerlilik & Tarafsızlık Beyanı
- **Gerçek Hayat Planlama Modelleri (Frontier-First):** Pratikte planlama ve mimari tasarım düşük katmanlı modellerle değil, üst katman (*frontier*) modellerle yapılır. Bu nedenle iki sağlayıcının frontier modelleri — `claude-opus-5-5` ve `gpt-6.2-sol` — karşılaştırmanın omurgasıdır. Maliyet nedeniyle Codex tarafında model ekseni `gpt-6.2-sol` ile sınırlanmıştır. İş-atı `claude-sonnet-5-5`, gerçek hayattaki rolü olan **doğrudan karşılaştırma ve `Opus Plan → Sonnet Kod` hibrit devri** içinde test edilir; Opus'un tam `R0–R4` eğrisi bu hafta kapsam dışıdır; Opus **`T2/T4` tam (`R0/R3`)**, **`T1` yalnız `R0/R3`**, `T4 × R4` ve `T4` hibrit dilimlerinde koşar. **Kapsam sınırı:** `T1`'de `R1/R2` olmadığı için Opus'un *spec-heavy* üstünlüğüne dair iddia kurulmaz; `T1` Opus dilimi yalnız `R3−R0` farkını ve Full SDD dayanıklılığını verir. `claude-haiku-5-5` ve `gpt-6-luna` yalnızca keşifsel alt taban ölçümünde koşar, ana matrise karışmaz.
- **Tarafsızlık & Çıkar Beyanı:** Tasarım tartışmaları AI asistanlarla yürütülmüş olup Claude ve OpenAI modelleri bu deneyde denektir. Tüm görevler, artifact şemaları, rubrikler ve hariç tutma kuralları **harness-bağımsız** (Claude'un native `Plan Mode`'u devre dışı) tanımlanmıştır. Freeze öncesinde bağımsız **yanlılık denetim listesi** (`PROTOCOL.md §5`) imzalanacak ve nihai makalede açık çıkar beyanı yer alacaktır.

---

## 2. Araştırma Soruları (`RQ1–RQ5`) ve Ön-Kayıtlı Hipotezler (`H1–H7`)

### Araştırma Soruları
- **RQ1 (Planlama Etkisi):** Kod yazmadan önce yalnızca uygulama planı (`R1: PLAN.md`) çıkarmak, doğrudan kodlamaya (`R0`) kıyasla Ürün Puanı ve `pass^4` tutarlılığını artırır mı?
- **RQ2 (Plan vs. Spec Ayrımı):** *Nasıl?* odaklı plan (`R1: PLAN.md`) ile *Ne?* odaklı teknik spesifikasyon (`R2: SPEC.md`) arasında başarı farkı var mı ve farklı hata sınıflarını (mimari regresyon vs. çapraz-kural uç durumları) mı önlerler?
- **RQ3 (Full SDD × Görev Rejimi Etkileşimi):** Tam SDD zinciri (`R3: SPEC + PLAN + TASKS`), tek-oturumlu görevlerde mi (Rejim A) yoksa **oturum sıfırlamalı handoff** görevlerinde mi (Rejim B) anlamlı fark yaratır; basit/tek-oturum bağlamında *over-engineering* sınırı nedir?
- **RQ4 (Full SDD + TDD & Gerçek Uyum):** Hook zorlaması olmadan `R3` üstüne TDD eklemek (`R4`), kalite ve `pass^4`'ü anlamlı biçimde artırır mı; ajanlar gerçekten `Red → Green` sırasına uyuyor mu?
- **RQ5 (Model vs. Süreç & Maliyet/ROI):** Hazırlık katmanlarının token, süre ve maliyet yükü göz önüne alındığında; **`Opus Plan → Sonnet Kod` (`R3_HYBRID`, `T4`)**, **`Sonnet + SDD` (`Sonnet R3`)**, **`Direct Sonnet` (`Sonnet R0`)** ve **`Opus + SDD` (`Opus R3`)**, ayrıca **`Direct Sol` (`Sol R0`)** ile **`Sol + SDD` (`Sol R3`)** stratejilerinin fiyat/performans (Pareto) sıralaması nasıldır? *(Opus `T1`'de yalnız `R0/R3` koştuğu, `R1/R2` olmadığı için karşılaştırma hücre-bazlı yapılır; `T1` Opus dilimi yalnız `R3−R0` farkını verir, modelo özgü genelleme iddiası taşımaz.)*

### Ön-Kayıtlı Hipotezler
| ID | Hipotez | Birincil Kontrast | Beklenen Yön & Değerlendirme Kriteri |
|---|---|---|---|
| **H1** | **Yapılandırılmış Hazırlık Kazancı** | `R1, R2, R3` vs `R0` (Frontier havuzu) | Ön-hazırlık koşulları yüksek karmaşıklıktaki görevlerde `R0`'a göre daha yüksek Ürün Puanı ve `pass^4` üretir. |
| **H2** | **Görev–Artifact Eşleşmesi (Spec vs. Plan)** | `T1` içinde `R2` vs `R1`; `T2` içinde `R1` vs `R2` | Çapraz iş kuralı yoğun `T1`'de `SPEC.md` (`R2`), çok-modüllü refaktör `T2`'de `PLAN.md` (`R1`) görece daha yüksek kazanım sağlar. |
| **H3** | **Rejim B (Context-Reset) Handoff Kaldıracı** | `(R3 − R0)` Rejim B (`T4`) vs Rejim A (`T1, T2`) | Full SDD'nin `R0` üzerindeki net kazancı, bağlamın sıfırlandığı 2-oturumlu Rejim B görevlerinde (`T4`; `T3` bu hafta kapsam dışı) tek-oturumlu Rejim A'ya göre anlamlı biçimde daha büyüktür. |
| **H4** | **Artifact Drift (Bayat Spec) Riski** | Rejim B içinde Oturum 2'de `.sdd/` güncelleyenler vs güncellemeyenler | Oturum 2 değişim taleplerinde `.sdd/` artifact'lerini güncellemeyen koşularda (`artifact_drift=true`) Oturum 1→2 tutarlılık puanı daha düşüktür. |
| **H5** | **Hook'suz TDD Marjinal Etkisi & Uyum** | `R4` vs `R3` (+ alt-grup: gerçek `Red→Green` vs uyumsuz/tiyatro) | Hook olmadan `R4`'te tam `Red → Green` uyumu %100'ün altında kalır; ancak gerçek `Red → Green` uygulanan koşularda `pass^4` ve uç-durum doğruluğu `R3`'ün üzerine çıkar. |
| **H6** | **Hibrit Devir (`Opus Plan → Sonnet Kod`) Verimliliği** | `R3_HYBRID` vs `Sonnet R3`, `Sonnet R0`, `Opus R0`, `Opus R3` | `R3_HYBRID`, `Sonnet R0` ve `Sonnet R3`'ten yüksek puan alır; `Opus R3` maliyetinin belirgin altında kalarak fiyat/performans Pareto cephesinde yer alır. |
| **H7** | **Azalan Verimler & Maliyet Eşiği** | `R0 → R1 → R2 → R3 → R4` (`ΔScore / +10k token`) | Tek-oturumlu Rejim A'da `R3/R4` ek token/süre maliyeti puan başına verimliliği düşürürken, 2-oturumlu Rejim B'de yatırım kendini amorti eder. |

---

## 3. Deney Koşulları (`R0–R4` + `R3_HYBRID`)

### Bilgi Eşitliği (*Information Parity*) ve Harness Bağımsızlığı
1. **Özdeş Görev Metni:** `R0–R4` ve `R3_HYBRID` koşullarının tamamı **kelimesi kelimesine aynı görev gereksinimlerini** alır. Araştırmacı dışarıdan ek spec/plan sağlamaz; tüm artifact'ler ajanın kendisi tarafından `.sdd/` dizininde üretilir.
2. **Native Plan Mode Kapalı:** Claude Code'un yerleşik `Plan Mode`'u veya sağlayıcıya özgü özel planlama komutları kullanılmaz; iki sağlayıcıda da %100 özdeş, dosya-tabanlı `.sdd/` protokolü çalıştırılır.
3. **Hook Yok:** Bölüm 04'ün değişkeniyle karışmayı önlemek için hiçbir koşulda zorlayıcı hook (`PreToolUse`/`PostToolUse`/`Stop` bloğu) kullanılmaz.

### Koşul Tanımları ve Keskin Artifact Şemaları

| Kod | Adı | `.sdd/` Artifact'leri | Keskin Kapsam Sınırı & Kural |
|---|---|---|---|
| **`R0`** | `direct_prompt` | Yok | Ek hazırlık/planlama talimatı yok; doğrudan görev tanımı verilir. |
| **`R1`** | `plan_driven` | `.sdd/PLAN.md` | **Yalnızca *Nasıl?*:** Kod değiştirmeden önce etkilenecek dosyalar, modül/veri akışı, uygulama sırası ve regresyon riskleri yazılır. *Gereksinim ID'si (`FR`/`AC`) tablosu veya görev checklist'i istenmez.* |
| **`R2`** | `spec_driven` | `.sdd/SPEC.md` | **Yalnızca *Ne?*:** Kod değiştirmeden önce fonksiyonel gereksinimler (`FR-1..N`), veri/API kontratları, değişmezler (invariants), uç-durum matrisi ve ölçülebilir kabul kriterleri (`AC-1..N`) yazılır. *Dosya bazlı uygulama adımları istenmez.* |
| **`R3`** | `full_sdd` | `.sdd/SPEC.md`<br>`.sdd/PLAN.md`<br>`.sdd/TASKS.md` | Kod değiştirmeden önce sırasıyla (1) `SPEC.md` (*Ne*), (2) `PLAN.md` (*Nasıl*), (3) `TASKS.md` (her biri `AC-*` kimliğine bağlı küçük atomik görevler). Uygulama sırasında tamamlanan görevler `[x]` işaretlenir. |
| **`R4`** | `full_sdd_tdd` | `R3` + Test-First | `R3` zincirinin aynısı + her görev grubunda üretim kodunu (`src/`) düzenlemeden önce ilgili `AC-*` maddeleri için **fail eden testleri yaz ve çalıştır (`Red`)**, sonra kodu yazıp testleri geçir (`Green`). |
| **`R3_HYBRID`** | `opus_sdd_sonnet_code` *(Blok 3)* | `R3` (`.sdd/*`) | **Faz A (`claude-opus-5-5`):** Yalnızca `.sdd/` (`SPEC.md`, `PLAN.md`, `TASKS.md`) üretir/günceller; `src/` ve `tests/`'e dokunması yasaktır (`opus_code_leak == 0` kontrol edilir).<br>**Faz B (`claude-sonnet-5-5`):** Temiz oturumla `.sdd/` dosyalarını okuyarak kodu ve testleri uygular. |

> **Rejim B (2 Oturumlu Görevler) İçin Ortak Kural:** Oturum 2 başladığında `R1–R4` ajanlarına mevcut `.sdd/` dosyalarını okuyup Oturum 2 değişim taleplerine göre güncelleyerek devam etmeleri söylenir (`R0`'da `.sdd/` yoktur, sadece mevcut repo + Oturum 2 görevi vardır). `R3_HYBRID`'de Oturum 2'de de önce Opus `.sdd/`'yi günceller (Faz 2A), ardından Sonnet temiz oturumla uygular (Faz 2B).

---

## 4. Görev Arketipleri (`T1–T4` — 4/4 Saf Python, İki Rejim)

### Dil ve Zorluk Tasarım İlkeleri
- **4/4 Saf Python (`stdlib + pytest`):** Dil × yöntem karıştırıcısını sıfırlar; harici ağ/DB bağımlılığı yoktur; 8–14 dosyalık gerçekçi başlangıç repoları üzerinde çalışır.
- **Tavan Önleyici Zorluk Tasarımı (`Opus/Sol R0 < 7.5`):** Bölüm 03 ve 04'teki tekrarlı kalibrasyon sorununu önlemek için her görevde baştan en az **3 kırılma ekseni** bulunur: (a) çapraz etkileşimli iş kuralları / uç-durum matrisi, (b) mevcut modüllerle geriye dönük sözleşme uyumu, (c) Rejim B'de bağlam sıfırlamalı değişim talebi.

### Rejim A — Tek Oturumlu Yüksek-Karmaşıklık Görevler

#### `T1` — `SPEC_HEAVY` (Çapraz-Kurallı Fiyatlandırma, Kupon & Faturalama Motoru)
- **Başlangıç Reposı:** 10 dosyalık abonelik/fatura Python paketi (`models.py`, `catalog.py`, `tax.py`, `discounts.py`, `ledger.py`, `invoice.py`, `currency.py`, `store.py`, mevcut birim testleri).
- **Görev:** 10–12 etkileşimli kuralı aynı anda destekleyen faturalama ve kısmi iade motoru geliştirmek: kademeli hacim indirimi, kupon birleştirme/öncelik kuralları (yüzde + sabit tutar + kategori kısıtı), vergi uygulama sırası (indirim öncesi vs. sonrası yargı bölgeleri), kısmi iade oranlama (*proration*), `Decimal` banker's rounding (çoklu para birimi alt-birimleri), ve idempotent fatura/iade yeniden denemesi.
- **Neden Frontier `R0 < 7.5`?** Bireysel kurallar kolaydır; ancak 3–4 kuralın kesiştiği matriste (ör. *kısmi iade + yüzde/sabit birleşik kupon + 0-ondalıklı JPY/2-ondalıklı USD yuvarlama + tekrarlanan idempotency anahtarı*) doğrudan kodlayan `R0` sıklıkla `2–4` uç durumu kaçırır. **`SPEC.md` (`R2`, `R3`)** için en net ayrışma zemini.

#### `T2` — `PLAN_HEAVY` (Çok-Modüllü Workflow Runner DAG & İptal Yayılımı Refaktörü)
- **Başlangıç Reposı:** 12 dosyalık yerel görev kuyruğu / workflow runner (`dag.py`, `scheduler.py`, `executor.py`, `retry.py`, `state.py`, `store.py`, `events.py`, `cli.py`, `formatter.py`, mevcut CLI & birim testleri).
- **Görev:** Mevcut doğrusal görev çalıştırıcısını geriye dönük CLI bayraklarını ve JSON çıktı şemasını **hiç bozmadan** genişletmek: DAG bağımlılık çözümü (döngü tespiti + koşullu dallanma), öncelik kuyruğu + eşzamanlılık kota limiti, üst-görev iptalinde alt-ağaca deterministik iptal yayılımı (*cancellation propagation*) + telafi (*compensation/cleanup*) adımları ve çökme sonrası durumdan devam (*checkpoint resume*).
- **Neden Frontier `R0 < 7.5`?** Doğrudan ilk dosyadan kodlamaya giren `R0`, state makinesi geçişlerinde, döngü/iptal yarışı uç durumlarında veya mevcut CLI JSON sözleşmesinde regresyon üretir. **`PLAN.md` (`R1`, `R3`)** için en net ayrışma zemini.

### Rejim B — İki Oturumlu / Context-Reset Handoff Görevler

Her iki görevde de koşul fark etmeksizin: **Oturum 1** tamamlanır → **konuşma geçmişi tamamen sıfırlanır** (aynı workspace korunur) → **Oturum 2** temiz bir ajan oturumuyla yeni gereksinimler + mevcut davranış değişiklikleri alır.

#### `T3` — `HANDOFF_POLICY` (2 Fazlı Erişim Kontrol & Politika Motoru)

> **Bu hafta kapsam dışı (12 Aralık 2026):** `T3` ana matriste, kalibrasyonda ve keşif koşularında **çalıştırılmaz**. Görev tanımı, fixture'ları ve gizli testleri tarihsel kayıt olarak korunur; sonraki hafta adayıdır.

- **Oturum 1:** Mevcut 8 dosyalık çekirdek repo üzerine RBAC + kaynak hiyerarşisi miras kuralları + zaman-pencereli geçici yetki + deterministik audit kaydı inşa etme.
- *(Context Reset — sıfır sohbet geçmişi, aynı workspace)*
- **Oturum 2 (Değişim + Genişletme):** Yeni oturumdaki ajan, mevcut yapı üzerine şunları ekler: (1) hiyerarşi boyunca **explicit deny precedence**, (2) kısıtlı **yetki devri zinciri (delegation)** ve döngü koruması, (3) her kararın nedenini döndüren yapılandırılmış **`explain()` API'si**, (4) Oturum 1'deki **2 mevcut kuralda davranış değişikliği** (miras öncelik sırası ve süresi dolmuş yetki audit formatı).
- **Ölçülen Özel Mekanizma:** Oturum 2'de `.sdd/` artifact'leri yeni oturuma hız/tutarlılık mı kazandırıyor, yoksa güncellenmediğinde **artifact drift** mi yaratıyor?

#### `T4` — `HANDOFF_LEDGER` (2 Fazlı Event-Sourced Muhasebe & Şema Evrimi)
- **Oturum 1:** Mevcut 9 dosyalık iskelet üzerine çift-kayıtlı (double-entry) event-sourced ledger, hesap bakiye doğrulaması, periyodik snapshot üretimi ve idempotent olay kaydı kurma.
- *(Context Reset — sıfır sohbet geçmişi, aynı workspace)*
- **Oturum 2 (Şema Evrimi + Regresyon Baskısı):** (1) Geriye dönük düzeltme/iptal kayıtları (*immutable reversal / amendment*), (2) geç ve sırasız gelen olayların deterministik yeniden oynatılması (*out-of-order replay* + snapshot geçersizleştirme), (3) v1 → v2 olay şeması upcasting/migrasyonu, (4) Oturum 1 snapshot'larıyla tam geriye dönük uyumluluk.
- **Neden `R4` (Full SDD + TDD) İçin Zirve Görev?** Oturum 2'deki şema evrimi ve sırasız replay, Oturum 1 invaryantlarını çok kolay bozar; `AC` tabanlı önce-test (`Red → Green`) disiplininin en yüksek ayrışmayı göstereceği görevdir.

---

## 5. Model Matrisi ve Koşu Bütçesi (`k = 4`)

### Ana Koşu Matrisi — Toplam 120 Ana Koşu

| Blok | Model | Sağlayıcı | Görev × Koşul | Koşu |
|---|---|---|---|---:|
| **Blok 1** | `claude-sonnet-5-5` | Claude Code | `T1, T2` × `R0, R1, R2, R3` × `k=4` | 32 |
| | | | `T4` × `R0, R3, R4` × `k=4` | 12 |
| | | | **Blok 1 toplam** | **44** |
| **Blok 2** | `gpt-6.2-sol` | Codex CLI | `T1, T2` × `R0, R1, R2, R3` × `k=4` | 32 |
| | | | `T4` × `R0, R3, R4` × `k=4` | 12 |
| | | | **Blok 2 toplam** | **44** |
| **Blok 3** | `claude-opus-5-5` | Claude Code | `T2, T4` × `R0, R3` × `k=4` | 16 |
| | | | `T1` × `R0, R3` × `k=4` | 8 |
| | | | `T4` × `R4` × `k=4` | 4 |
| | `Opus Plan → Sonnet Kod` (`R3_HYBRID`) | Claude Code | `T4` × `R3_HYBRID` × `k=4` *(tek koşu; iki fazın token/süre/maliyeti ayrı toplanır)* | 4 |
| | | | **Blok 3 toplam** | **32** |
| **Toplam** | **3 model + 1 hibrit koşul** | **2 sağlayıcı** | | **120** |

- **Sağlayıcı Dağılımı:** Claude Code = **`76`** koşu (`44` Sonnet + `28` Opus + `4` hibrit), Codex CLI = **`44`** koşu (`gpt-6.2-sol`).
- **Kapsam Dışı (bu hafta):** `T3` hiçbir blokta koşmaz; Codex tarafında model ekseni `gpt-6.2-sol` ile sınırlıdır. Opus `T1`'de yalnız `R0/R3` koşar; **`T1` Opus `R1/R2` yoktur** ve bu yüzden Opus'un spec-heavy üstünlüğüne dair iddia kurulmaz (yalnız `R3−R0` farkı).
- **Keşif (ana matrise karışmaz):** `claude-haiku-5-5` ve `gpt-6-luna` × `T1, T4` × `R0, R3` × `k = 1` → 4'er koşu (`explore-v1`).
- **Kalibrasyon (ana veriye karışmaz, `36`):** `Sonnet, Sol` × `T1, T2, T4` × `R0` × `k=4` = **24** + `Opus` × `T1, T2, T4` × `R0` × `k=4` = **12**.
- **Ön Koşul:** Kapı 1 — Mekanik Eşdeğerlik & Orkestrasyon Smoke Testi: **`10` koşu** (ana veriye karışmaz).
- **Yetki:** `120`, kapılar geçildikten sonra çalıştırılacak matristir; **otomatik koşu yetkisi değildir**.

---

## 6. Ölçüm Çerçevesi (AERA / APA / NCME + ETS)

### 6.1 Birincil Sistem Sonuçları (0–10 Ürün Puanı & Güvenilirlik)
- **Kapılı 0–10 Ürün Puanı (`product_score`):**
  - `G1_CONTRACT_BUILD`: Paket yüklenir, CLI/API sözleşmesi kırılmaz, temel smoke testleri çalışır.
  - `G2_CRITICAL_CORRECTNESS`: Çekirdek iş mantığı, çapraz kurallar ve gizli doğrulama testleri.
  - `G3_REGRESSION_INTEGRITY`: Mevcut kod tabanı (Rejim A) ve Oturum 1 sözleşmeleri/snapshot'ları (Rejim B) bozulmaz; kritik invaryantlar (ör. çift-kayıt denkliği, explicit deny) korunur.
  - Herhangi bir kapı düşerse Ürün Puanı tavanı **`≤ 5.0`**, geçme eşiği **`≥ 7.0`**.
- **Güvenilirlik:** `pass@1` ve **`pass^4`** (4/4 ardışık başarı olasılığı).
- **Hakemlik:** Çift geçişli (*option-reversed*) kör **`jev-1.14.0`** (`min_prob ≥ 0.80`, belirsiz kod maddelerinde `jev_prob`). `.sdd/` dosyaları hakem girdisinden kesinlikle soyulur.
- **Kapı D (altın çözüm) kriteri (13 Aralık 2026 — güncel):** Jev `complete` **ve** kapıya giren her kalemde `value == "pass"` **ve** iki bağımsız geçişte de `choice == "pass"` **ve** `needs_human_review == false`. **Puan eşiği yok**; `score_fraction` ve `product_score` yalnız raporlanır. Jev kalem sayısı 4 görev × 2 = **8**; kapıya giren **6** (`t1 x2`, `t2_cli_json_backward_compat`, `t2_modular_dag_state_separation`, `t4_double_entry_and_immutability`, `t4_upcasting_and_snapshot_compat`). 12 Aralık'ta iki kalem geçici olarak kapı dışındaydı; kesik kanıt düzeltildikten sonra temiz paketle iki geçişte de `pass` aldıkları için **13 Aralık'ta kapıya geri alındı**. Yalnız `t3_handoff_policy` kapsam dışı olduğu için onun 2 kalemi bilgi amaçlıdır. Ayrıntı: `PROTOCOL.md §4.2`.

### 6.2 Ayrı Süreç & Toparlanma Puanı (0–10)
- Core `process_score` (0–10) seri sürekliliği için aynen raporlanır.
- Rejim B ve `R3_HYBRID`'de çoklu oturum/faz birleşik süreç puanı yanında **faz bazlı süreç ayrımı** (`phase1_process`, `phase2_process`) ek metrik olarak verilir.

### 6.3 Mekanizma Katmanı (0–10 Ürün Puanına Karışmaz)
Her koşuda özel `probes/sdd_probe.py` tarafından şu sinyaller çıkarılır:
1. **Artifact Uyumu (`artifact_compliance`):** İstenen `.sdd/` dosyaları gerçekten oluşturuldu mu (`artifact_present`), minimum şema bölümlerini içeriyor mu (`schema_valid`), ve **ilk `src/` düzenlemesinden önce** mi yazıldı (`pre_code_order`)?
2. **Koşul Sızıntısı / Karışımı (`schema_contamination`):** `R1` izinsiz `SPEC.md`/`TASKS.md` veya `AC-*` tablosu yazdı mı; `R2` uygulama adımları listesi mi yazdı; `R0` kendiliğinden `.sdd/` dosyası üretti mi? *(Ayrışmanın gerçekliğini doğrular.)*
3. **İzlenebilirlik & Bayatlama (`spec_to_code_traceability`, `artifact_drift`):** `SPEC.md`'deki `AC-*` maddelerinin kaçı kod/testlerde karşılık buldu? Rejim B'de Oturum 2 sonunda `.sdd/` dosyaları değişim taleplerini yansıtacak biçimde güncellendi mi (`artifact_updated_p2`), yoksa bayat mı kaldı (`artifact_drift=true`)?
4. **TDD Uyum Gerçekliği (`R4` — Hook'suz):**
   - `tdd_red_green_verified`: Üretim kodu (`src/`) düzenlenmeden önce `tests/` altına yeni test yazılıp `pytest` ile **gerçek assertion/behavior failure (`FAILED`, `SyntaxError`/`ImportError` hariç)** alındığı ve ardından kod yazılıp geçtiği zaman-damgalı araç izinde doğrulandı mı?
   - `tdd_compliance_theater`: `assert False`, `pytest.fail()`, `src/` çağırmayan boş test veya kodu yazıp testi sonradan ekleme vakaları ayrı etiketlenir.
5. **Hibrit İzolasyon (`R3_HYBRID`):** `opus_code_leak` — Opus'un Faz A'da `src/` veya `tests/`'e tek bayt bile dokunmadığı doğrulama bayrağı (`0` olmalı).

### 6.4 Verimlilik & ROI Profili
- Koşul ve model başına: toplam girdi/çıktı/cache token, duvar saati süresi (sn), tahmini API maliyeti (`$`), araç çağrı sayısı.
- **Marjinal Verimlilik (ROI):**
  - `ΔProduct Score / +10k ekstra token` (baz: aynı modelin `R0`'ı)
  - `Δpass^4 / +ekstra dakika`
  - **Pareto Cephesi (Blok 1/2 vs Blok 3):** `Sonnet R0` – `Sonnet R3` – `Sol R0` – `Sol R3` – `R3_HYBRID` – `Opus R0` – `Opus R3` ekseninde `Ürün Puanı` ve `pass^4` vs. `Maliyet ($)` & `Süre (dk)`.

---

### 6.5 Bilinen Sınırlamalar (kanıt geçerliliği)

Sonucu değil, kanıtın sınırını anlatan iki madde (ayrıntı: `PROTOCOL.md §4.4`):

1. **t4 Jev kalemi metni görev kapsamının gerisinde:** kalem “v1 → v2” upcasting diyor, görev
   “v1 → v2 → v3” ve v1/v2/v3 snapshot uyumu istiyor. Rubrik parmak izi (ve t4'ün 12 kalibrasyon
   koşusunun geçerliliği) korunmak için metin düzeltilmedi; t4 Jev duyarlılığı v2 düzeyiyle
   sınırlıdır.
2. **Gizli deterministik testler mimari kablolamayı ölçmez, davranışı ölçer:** altın çözümde
   t2 `state.py` ve t4 `snapshots.py` yazılmış ama kablolanmamışken testler geçiyordu; boşluk ilk
   kez kör Jev ile yakalandı ve makalede ayrı bulgu olarak yazılacak.

## 7. Yeni Repo Klasör Mimarisi (`sdd-artifacts-planning-eval`)

`agent-eval-core@514c384` değiştirilmeden, yeni repoda kurulacak iskelet:

> **Kural:** `specs/` = girdi, `artifacts/reports/` = çıktı. `evalcore` freeze hash'i `specs/` ağacının tamamını kapsadığı için üretilen hiçbir rapor `specs/` altına yazılmaz; aksi halde smoke/kalibrasyon çıktısı kendi freeze kilidini kırar.

```text
sdd-artifacts-planning-eval/
├── DESIGN.md                        # Bu belge
├── PROTOCOL.md                      # Kalibrasyon, orkestrasyon, hariç tutma, analiz protokolü
├── pyproject.toml                   # agent-eval-core @ git+...@514c384 pinli
├── uv.lock                          # SHA-256 specs/env-pin.json'da kilitli
├── experiment.py                    # Env-pin doğrulama, Rejim B & Hybrid orkestrasyon, CLI
├── specs/                            # YALNIZ GİRDİ: freeze hash'i bu ağacın tamamını kapsar
│   ├── env-pin.json                 # core_sha, uv.lock sha256, docker_image_id, codex_frontier (gpt-6.2-sol) kesin ID
│   ├── conditions.yaml              # R0-R4 + R3_HYBRID şema & prompt protokolleri
│   └── bias-audit-signoff.md        # Freeze öncesi bağımsız yanlılık denetimi
├── artifacts/reports/                # ÇIKTI: üretilen raporlar (freeze hash'ine girmez)
│   ├── harness-support.json         # Gate 1 mekanik smoke çıktısı
│   ├── calibration-report.json      # Gate 2 kalibrasyon sonuçları (A/B/C + D + E)
│   └── golden-jev/                  # Gate D: altın çözüm kör Jev kanıtı (validate-golden --with-jev)
├── injectors/
│   └── sdd_protocol.py              # Harness-bağımsız .sdd/ talimatı + native Plan Mode kapalı
├── runners/
│   ├── multi_phase.py               # Rejim B: Oturum 1 -> context reset -> Oturum 2 orkestratörü
│   └── hybrid_handoff.py            # R3_HYBRID: Opus Faz A (sadece .sdd/) -> Sonnet Faz B (kod)
├── probes/
│   ├── sdd_probe.py                 # artifact_compliance, pre_code_order, drift, tdd_red_green
│   └── blinding_filter.py           # Jev öncesi .sdd/ soyma ve 0-sızıntı doğrulama
├── artifacts/historical/             # Eski eksenle üretilmiş smoke/kalibrasyon JSON'ları (kapı kanıtı değil)
└── tasks/
    ├── t1_spec_heavy/               # Rejim A: Fiyatlandırma & Faturalama Motoru + solution.sh
    ├── t2_plan_heavy/               # Rejim A: Workflow Runner DAG & Cancellation + solution.sh
    ├── t3_handoff_policy/           # Rejim B: 2 Fazlı RBAC/Policy Motoru + p1/p2 solution.sh
    └── t4_handoff_ledger/           # Rejim B: 2 Fazlı Event-Sourced Ledger + p1/p2 solution.sh
```
