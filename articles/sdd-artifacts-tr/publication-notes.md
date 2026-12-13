# Yayın notları — AI Günlükleri / 05 (TR)

## Durum
Taslak. Yayın, görsel üretimi ve blog/Medium paylaşımı **Ayhan onayına bağlı**.

## Başlık alternatifleri
- Ajanlara Önce Plan Yazdırmak Kodu İyileştiriyor mu? SDD, Artifact ve TDD (seçilen)
- 120 Koşuda SDD: Nerede İşe Yaradı, Nerede Yaramadı?
- "Önce Spec Yaz" Tavsiyesi Ajanlarda Neden Tek Başına Yetmiyor?

## Medium etiketleri
Artificial Intelligence, Software Engineering, AI Agents, Claude Code, Codex, Test Driven Development

## LinkedIn paylaşım taslağı
120 koşuda ajanlara önce spec/plan/tasks yazdırdık. Tek net kazanç iki oturumlu handoff görevindeydi: Sonnet'te 1/4 → 3/4. Tek oturumlu işlerde kazanç yok. Hibrit (Opus plan → Sonnet kod) aynı ürünü 4.7× maliyetle üretti. Ve ilk tablodaki "sıra ihlali" bulgusu bir ölçüm hatasıydı; düzelttik.

Araştırma: https://github.com/ayhanblt/sdd-artifacts-planning-eval

## Kaynak ve sayı disiplini
- Tüm sayılar `NIHAI_SONUCLAR.md` ve `RAPOR.md` ile birebir; yeni hesap yok.
- R0 uyumu metinde "N/A" olarak anılır, başarı sayısı olarak kullanılmaz.
- "Sıra ihlali daha iyi üretti" iddiası metinde açıkça çürütülür.
- Opus'un T1/T2'de R1/R2'si olmadığı için "Opus'ta spec daha iyi" iddiası kurulmaz.
- p-değeri yok; bulgular keşifsel etiketli.

## Yayın öncesi kontrol listesi
- [ ] Kapak/figür üretimi (bu taslakta görsel yok; Bölüm 04'teki `figures/` yapısı örnek alınabilir)
- [ ] Grafiklerde kullanılacak hücre değerleri `artifacts/reports/main-v1_analysis.json` ile son kez karşılaştırılmalı
- [ ] `pass^4 = 0` ve iki değerli ölçek uyarısı başlık altında korunmalı
- [ ] Sol için ikinci kanal eksikliği ve harness≠model notu korunmalı
- [ ] Yayın öncesi Ayhan onayı

## Veri erişimi ve gizlilik
- Koşu kayıtları (capture, transcript) repoda yayımlanmıyor; makalede yalnız `RAPOR.md` ve `artifacts/main-v1/NIHAI_SONUCLAR.md` kaynak olarak gösterilir.
- Gizlilik taraması: 120 manifestte kullanıcı yolu (`/Users/...`) **0**, auth/anahtar izi **0** (Katip Ali taraması; bu turda yeniden kontrol edildi).
- Jev paketleri körlük kurallarıyla üretilmiş; koşul/model kimliği içermiyor. Ham Jev paketleri ve koşu izleri yayımlanmıyor.
