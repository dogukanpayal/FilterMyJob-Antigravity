---
name: ilan-degerlendir
description: >-
  FilterMyJob projesinde yeni iş ilanlarını tarar veya bekleyen ilanları data/profile.json
  aday profiline göre Antigravity ile derinlemesine değerlendirip doğrudan data/jobs.db içine yazar.
  Kullanıcı "yeni ilanları tara ve değerlendir", "bekleyen ilanları incele", "ilanları CV'me göre puanla"
  veya "/ilan-degerlendir" dediğinde kullan.
---

# FilterMyJob — Antigravity İlan Değerlendirme Akışı

Bu yetenek, harici bir API anahtarı gerektirmeden **Antigravity'nin kendi zekasıyla** iş ilanlarını adayın `data/profile.json` profiline ve hedef şehir ayarlarına göre incelemesini sağlar.

## Adım Adım İş Akışı

1. **Ön Kontrol (`stats`):**
   - İlk olarak profil ve şehir ayarlarının hazır olup olmadığını gör:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py stats
     ```
   - `active_profile` boş (`null`) ise kullanıcıya önce **`/kurulum`** yapmasını öner ve dur.

2. **İstenirse Gün, Şehir veya Kaynak Ayarını Güncelle (`config`):**
   - Kullanıcı sohbetten süre, şehir veya kaynak belirttiyse *(ör. "son 7 günü tara", "Türkiye 30 gün, global 7 gün tara", "İzmir'i de ekle")*, önce ayarları güncelle:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py config --days 7
     # veya bölgesel / şehirli:
     .\.venv\Scripts\python.exe scripts\ag_bridge.py config --cities "İstanbul" --local-days 30 --tr-days 30 --global-days 7 --sources linkedin
     ```

3. **İlanları Çek ve Hazırla:**
   - Kullanıcı yeni tarama istediyse:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py scan-and-export --out data\pending_for_ag.json --limit 60
     ```
     *(Tek seferlik süre/şehir geçersiz kılma için `--days`, `--local-days`, `--tr-days`, `--global-days`, `--cities`, `--sources` bayrakları eklenebilir.)*
   - Kullanıcı web panelinden zaten tarama yaptıysa ve yalnızca bekleyenleri incelemek istiyorsa:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py export-pending --out data\pending_for_ag.json --limit 60
     ```

4. **Aday Profilini, Hedef Şehirleri ve İlanları Oku:**
   - `data/pending_for_ag.json` dosyasını `read_file` ile oku (bu pakette `profile`, `search_config.office_cities`, `search_config.only_target_cities_in_office` ve `jobs` listesi birlikte gelir).
   - `pending_count == 0` ise kullanıcıya bekleyen yeni ilan olmadığını bildir ve dur.

5. **Gerçekçi Kıdem, Beceri ve Konum Değerlendirmesi Yap:**
   - Her ilan için şu ölçütleri katı biçimde uygula:
     - **Deneyim & Kıdem:** Adayın gerçek deneyimi (`experience_years`, `seniority_level`) ile ilandaki yıl/kıdem şartını (`exclude_signals`) kıyasla. Deneyim farkı yüksekse veya dışlama sinyali varsa yüksek puan verme (`<45` ver ve `risk_note` içine yaz).
     - **Teknoloji Örtüşmesi:** Adayın `profile.primary_skills` ve `profile.secondary_skills` listeleriyle ilanın gerçek gereksinimlerini dürüstçe eşleştir (`matched_skills`, `missing_skills`).
     - **Gizli Ofis / Vize Tuzakları:** Başlıkta `Remote` yazsa da açıklamada `search_config.office_cities` dışındaki bir şehirde fiziksel ofis şartı varsa (ve `only_target_cities_in_office == true` ise) `work_mode_override: "in_office"`, `rule_passed_override: false`, `rule_reason_override: "Açıklamada hedef şehir dışı fiziksel ofis şartı var."` ekle. Yalnızca ABD/AB vb. çalışma izni isteyen ilanlarda `visa_or_relocation_flag: true` ve kısa Türkçe `visa_note` yaz.

6. **Sonuçları Veritabanına Yaz:**
   - Aşağıdaki şemada JSON üretip `data/ag_evaluations.json` dosyasına yaz ve uygula:
     ```json
     {
       "evaluations": [
         {
           "job_id": 12,
           "fit_score": 84,
           "fit_summary": "Adayın ana becerileri ve deneyim düzeyiyle doğrudan örtüşüyor.",
           "matched_skills": ["Python", "FastAPI", "PostgreSQL"],
           "missing_skills": ["GraphQL"],
           "risk_note": "Görüşmede ilgili proje deneyimini öne çıkarmak faydalı olur."
         }
       ]
     }
     ```
   - Veritabanına kaydet:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py apply-evaluations data\ag_evaluations.json
     ```

7. **Özet Sun:**
   - Kaç ilanın **Sana Uygun (60+)**, kaçının **Elenenler (<40 veya konum dışı)** havuzuna ayrıldığını ve en iyi 3–5 ilanı bağlantılarıyla özetle; kullanıcının web panelinden (`http://127.0.0.1:8000`) inceleyip başvurabileceğini hatırlat.
