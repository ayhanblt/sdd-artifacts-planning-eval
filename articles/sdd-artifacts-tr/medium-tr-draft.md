# Ajanlara Önce Plan Yazdırmak Kodu İyileştiriyor mu? SDD, Artifact ve TDD

*120 koşuda `.sdd/` dosyalarının, artifact-first disiplinin ve test-önce yaklaşımının ne zaman işe yaradığını, ne zaman yaramadığını ölçtük.*

Serinin önceki bölümlerinde ajanlara verdiğimiz kuralların, bağlamın ve otomatik denetimlerin (hook'ların) sonucu nasıl değiştirdiğine baktık. Bu bölümde daha tanıdık bir soruya döndüm: **Koda başlamadan önce spec, plan ve görev listesi yazmak gerçekten daha iyi kod üretiyor mu?**

Yazılım ekiplerinde yaygın bir varsayım var: önce ne yapılacağını yaz, sonra yap. Ajanlar için de aynı şey öneriliyor. Peki bu, ölçülebilir bir kazanç sağlıyor mu, yoksa sadece daha çok dosya mı üretiyor?

Kısa cevap: **bu görevlerde çoğunlukla hayır.** Tek belirgin kazanç, iki oturumlu bir handoff görevinde ve tek bir modelde çıktı. Ayrıntılar ve nedenleri aşağıda.

## Ne test ettik?

Üç görev ailesi seçtik. Hepsi saf Python; amaç programlama dilini sabit tutup yöntemin etkisini görmek.

| Görev | Ne tür bir iş? | Kaç oturum? |
| --- | --- | --- |
| **T1 — SPEC_HEAVY** | Çapraz iş kuralları yoğun (fiyatlama, kupon, vergi) | Tek oturum |
| **T2 — PLAN_HEAVY** | Çok modüllü refaktör ve iş akışı | Tek oturum |
| **T4 — HANDOFF_LEDGER** | Birinci oturumda plan, ikinci oturumda uygulama; bağlam sıfırlanıyor | İki oturum |

Altı çalışma koşulu tanımladık:

| Koşul | Ajan ne yapıyor? |
| --- | --- |
| **R0** | Doğrudan görev; artifact yok |
| **R1** | Önce `.sdd/PLAN.md` (nasıl yapılacak) |
| **R2** | Önce `.sdd/SPEC.md` (ne yapılacak) |
| **R3** | Tam zincir: `.sdd/SPEC.md` → `.sdd/PLAN.md` → `.sdd/TASKS.md` |
| **R3_HYBRID** | Opus plan yazar, Sonnet kodu yazar (yalnız T4) |
| **R4** | Tam zincir + hook'suz test-önce (Red → Green) disiplini |

Üç model kullandık: `claude-opus-5-5`, `claude-sonnet-5-5` ve `gpt-6.2-sol`. Her hücrede **k=4** tekrar; toplam **30 hücre × 4 = 120 koşu**. Ayrıca 36 koşuluk bir kalibrasyon seti çalıştırdık; kalibrasyon ana sonuçlara karışmıyor, yalnızca ölçüm zincirinin çalıştığını doğruluyor.

## "Başarı"yı nasıl ölçtük?

Üç deterministik kapı kullandık: kod derleniyor ve çalışıyor mu (**G1**), kritik doğruluk testleri geçiyor mu (**G2**), kritik güvenlik kuralları sağlanıyor mu (**G3**). Ürün puanı 0–10 arasında; kapılardan biri düşerse puan **5,00'e kırpılıyor**.

Bunun önemli bir sonucu var: bu çalışmada ürün puanı pratikte **iki değerli** hale geldi. 120 koşunun **85'i tam 5,00** (83'ü kapı kırpması, 2'si kırpılmamış), 10'u 10,00; aradaki değerler küçük kesintiler. Yani "ortalama puan" aslında geçiş oranının başka bir yazımı. Bu yüzden aşağıda ortalamaların yanında **kaç koşunun geçtiğini** de veriyorum.

Değerlendirmeyi iki katmanlı yaptık: deterministik testler + kör hakem (Jev). Hakem, hangi koşulda üretildiğini bilmeden puanlıyor; `.sdd/` dosyaları ve ajan izleri hakem paketinden tamamen çıkarılıyor.

## Sonuç: 120 koşuda 11 başarı

Toplam **11/120 (%9,2)** koşu geçti. Dağılım çarpıcı:

- 10 başarı **T4**'te (iki oturumlu görev), 1 başarı T1'de.
- **T2'de hiç başarı yok.**
- Hiçbir hücrede 4/4 yok; yani `pass^4 = 0`.

Koşul bazında ürün puanı ve geçiş sayıları:

| Model | R0 | R3 | R4 | Hibrit |
| --- | --- | --- | --- | --- |
| Opus | 5.83 (2/12) | 5.42 (1/12) | 6.25 (1/4, T4) | — |
| Sonnet | 5.28 (1/12) | 6.24 (3/12) | 6.25 (1/4, T4) | 6.25 (1/4) |
| Sol | 4.92 (0/12) | 4.98 (0/12) | 5.00 (0/4, T4) | — |

### Tek belirgin kazanç: Sonnet + T4 + R3

Aynı görev içinde, aynı modelde, tek fark artifact zinciri:

- Sonnet, T4, R0: **6.25**, 1/4 geçiş
- Sonnet, T4, R3: **8.75**, 3/4 geçiş

Yani iki koşu daha geçti; fark **+2.50**. Bu, matristeki en net pozitif sinyal. Ama dört tekrarda iki ek geçiş, istatistiksel bir kanıt değil; **keşifsel bir öncül**. Ayrıca aynı koşul Opus'ta ters yönde: Opus T4'te R0 7.50 (2/4) iken R3 6.25 (1/4) — **−1.25**.

Tek oturumlu görevlerde ise tablo düz: T1 ve T2'de R3−R0 farkları en fazla +0.19 (çoğu 0.00–0.19) ve hiçbiri yeni bir geçiş üretmiyor. Yani **"önce spec/plan yaz" tek oturumlu işlerde bu veride işe yaramadı.**

### Plan mı, spec mi?

T1'de Sonnet için R2 (spec) 6.08, R1 (plan) 4.87 görünüyor; ama fark tek bir koşudan geliyor (9.51). Diğer üç koşu 4.87–5.00. T2'de ise R1 ve R2 birebir aynı: 5.00. Yani "SPEC-heavy görevde spec, PLAN-heavy görevde plan daha iyi" beklentisi bu veride **desteklenmiyor**.

## Bizi yanıltan metrik: "artifact-first uyumu"

Bu bölümün en öğretici kısmı bir hata hikâyesi.

Başlangıçta, ürettiğimiz tabloda Sonnet R3'ün artifact-first uyumu **0.083 (1/12)** görünüyordu. Yorum şuydu: "Sonnet artifact'leri üretiyor ama kodu onlardan önce yazıyor." Hatta "sırayı bozanlar daha iyi üretti" gibi bir bulgu bile çıkmıştı.

Sonra ham oturum kayıtlarını yeniden okuduk. Gerçek şuydu: ajanların `cd .sdd && cat > SPEC.md` biçimindeki yazımları ve Python içindeki `open(...,'w')` çağrıları ölçüm aracımız tarafından **hiç yakalanmıyordu**. Yani sıra doğruydu; ölçüm yanlıştı.

Ölçümü düzelttikten sonra:

- Sonnet R3 **12/12 uyumlu**.
- 120 koşunun 18'inde yalnız uyum/sıra metrikleri değişti; **ürün puanları ve hakem sonuçları değişmedi**.
- İkinci bağımsız kanal (hook kayıtları) Claude koşularında **76/76 aynı yazma sırasını** doğruladı.

Buradan çıkan ders, sonuçtan daha değerli: **türetilmiş metrikler, ikinci bir kanal ve düzeltme geçmişi olmadan iddia kurmaya yetmiyor.** "Sıra ihlali daha iyi üretti" bulgusu tamamen ölçüm hatasıydı ve rapora alınmadı.

Bu arada uyum oranları yüksek çıksa da ürün puanı düşük kaldı: uyumlu olmak (dosyaları doğru sırada üretmek) tek başına kaliteli çıktı getirmedi. Uyum ile ürün arasında **olumlu bir ilişki göremedik**; "uyum zararlı" demek de yanlış olur, sadece bu ölçekte bir ilişki görünmüyor.

## Hibrit devir kazandırmadı

"Opus planlasın, Sonnet kodlasın" fikri cazip. Ama T4'te ölçtüğümüzde:

| Koşu | Ürün | Geçiş | Süre | Maliyet |
| --- | --- | --- | --- | --- |
| Sonnet R0 | 6.25 | 1/4 | 1.6 dk | $0.28 |
| **Sonnet R3** | **8.75** | **3/4** | 2.5 dk | $0.42 |
| Sonnet R3_HYBRID | 6.25 | 1/4 | 9.9 dk | $1.98 |
| Opus R3 | 6.25 | 1/4 | 7.1 dk | $1.81 |

Hibrit, tek başına Sonnet'in R3 haliyle aynı ürünü bile vermedi; R0 ile aynı yerde kaldı ve Sonnet R3'e göre **4.7 kat maliyet, 4.0 kat süre** harcadı. "Daha güçlü model planlasın" varsayımı bu görevde karşılığını vermedi.

## Test-önce disiplini: söylemek yetmiyor

R4 koşulunda ajana test-önce (Red → Green) çalışması söyleniyor; hiçbir hook zorlamıyor.

- Claude modellerinde gerçek Red → Green **0/8**.
- Sol'da **4/4** gerçek Red → Green görüldü, ama Sol hiçbir koşulda geçemedi.

Yani bu harness'te "prompt'ta TDD söylemek" test disiplini üretmedi. TDD isteniyorsa hook veya otomatik kontrol gerekiyor; bu, serinin önceki bölümündeki hook bulgusuyla tutarlı.

## Sınırlar

Bu sonuçları okurken akılda tutulması gerekenler:

- **Küçük örneklem:** hücre başına 4 koşu; güven aralıkları geniş (ör. Sonnet R3 için 4.99–7.50). Otuz hücrede çoklu karşılaştırma düzeltmesi yok.
- **İki değerli ölçek:** ürün puanının büyük kısmı 5.00 (kapı kırpması) veya 10.00. Bu, küçük farkları görünmez kılıyor.
- **`pass^4 = 0`:** hiçbir hücrede dörtte dört yok.
- **R0'da uyum N/A:** artifact istemeyen koşulda "uyum 1.00" boş bir doğrudur; raporda başarı olarak sunulmadı.
- **Opus kapsamı eksik:** T1/T2'de Opus'un R1/R2 koşuları yok; bu yüzden "Opus'ta spec daha iyi" gibi bir iddia kurulamaz.
- **Sol'un 44 koşusunda ikinci kanal yok:** Claude'da çift kanal doğrulaması var, Sol'da yok.
- **Sıra metriği yalnız ilk yazımı ölçüyor:** iki oturumlu görevde ikinci oturumun güncelleme sırası ölçülmedi.
- **Harness ≠ model:** Sol ile Claude arasındaki fark yalnız modele yazılamaz; CLI, token muhasebesi ve effort ayarı da değişiyor.
- **Formel hipotez testi yok:** p-değeri üretmedik; bulgular keşifsel.

## Ne yapmalı?

1. **Artifact-first protokolü her yere varsayılan yapmayın.** Bu veride tek oturumlu, küçük görevlerde kazanç görünmedi.
2. **Bağlam sıfırlanan işlerde deneyin.** Tek pozitif sinyal iki oturumlu handoff görevindeydi (Sonnet, T4, R3). Ekip içi devir teslimlerde spec/plan zinciri mantıklı bir başlangıç olabilir.
3. **"Doküman üretti" ile "dokümanı kullandı" ayrımını ölçün.** Uyum oranı yüksek olsa da ürün kalitesi artmayabilir.
4. **TDD'yi otomasyona bağlayın.** Hook olmadan test-önce davranışı bu harness'te oluşmadı.
5. **Türetilmiş metriklere ikinci kanal ekleyin.** Bizim "sıra ihlali" bulgumuz bir ayrıştırıcı hatasıydı; ikinci kanal olmasaydı yanlış bir sonucu yayınlayacaktık.

Ham veri ve nihai sonuçlar: [github.com/ayhanblt/sdd-artifacts-planning-eval](https://github.com/ayhanblt/sdd-artifacts-planning-eval) — `RAPOR.md` (11 bölüm + Ek A: 30 hücre dökümü) ve `artifacts/main-v1/NIHAI_SONUCLAR.md` (özet istatistikler) repoda yayımlanıyor; ham koşu kayıtları (capture, transcript) gizlilik nedeniyle repoda yer almıyor.

*Bu yazı bir araştırma taslağıdır; sayılar 120 koşuluk ana matrise ve 36 koşuluk kalibrasyona dayanır. Bulgular bu görevler, modeller ve harness'lerle sınırlıdır.*
