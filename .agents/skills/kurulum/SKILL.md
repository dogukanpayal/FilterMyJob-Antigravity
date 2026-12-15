---
name: kurulum
description: >-
  FilterMyJob projesinde ilk kez başlarken sanal ortamı kontrol eder, adayın CV'sini okuyup
  data/profile.json oluşturur ve hedef şehir, uzaktan/hibrit filtreleri ile tarama ayarlarını
  data/jobs.db içine kaydeder. Kullanıcı "/kurulum", "ilk kurulumu yap", "ayarlarımı yap" veya
  "CV'mi yükle" dediğinde ya da data/profile.json henüz yokken kullan.
---

# FilterMyJob — İlk Kurulum Sihirbazı (`/kurulum`)

Bu beceri, yeni bir kullanıcının projeyi hiçbir kod dosyasına dokunmadan yalnızca Antigravity sohbeti üzerinden sıfırdan kendi CV'sine ve şehrine göre kurmasını sağlar.

## Adım Adım Kurulum Akışı

1. **Python ve Sanal Ortam (`.venv`) Kontrolü:**
   - Proje kökünde `.venv\Scripts\python.exe` var mı kontrol et.
   - Yoksa önce sistemde `python --version` çalışıyor mu kontrol et; çalışıyorsa:
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\python.exe -m pip install --upgrade pip
     .\.venv\Scripts\python.exe -m pip install -r requirements.txt
     ```
   - `python` bulunamazsa kullanıcıya Python 3.10+ kurup kurulumda **"Add Python to PATH"** seçeneğini işaretlemesini söyle ve dur.

2. **Adayın CV ve Profil Bilgilerini Topla:**
   - Kullanıcıdan CV dosyasının yolunu (PDF/TXT/DOCX — doğrudan `read_file` ile okuyabiliyorsan oku, okuyamadığın bir formatta ise CV metnini sohbete yapıştırmasını iste) veya kısa özgeçmiş bilgilerini iste.
   - CV'den şu alanları dürüst ve gerçekçi biçimde çıkarıp kullanıcıya kısa bir özetle onaylat:
     - `full_name`, `headline`, `experience_years` (gerçek iş/staj toplam yılı), `seniority_level` (`Junior` / `Mid-Level` / `Senior` / `Lead`), `education`
     - `target_titles` (LinkedIn aramasında kullanılacak en fazla 6 ana rol başlığı)
     - `primary_skills` (en güçlü ana beceriler — 2x ağırlıklı)
     - `secondary_skills` (destekleyici teknolojiler)
     - `exclude_signals` (kıdem/rol dışlama sinyalleri; ör. Junior aday için `"Senior", "Principal", "Staff", "5+ years", "5+ yıl"`)
     - `languages`, `summary`, `suggested_queries`
   - JSON'u geçici bir dosyaya (ör. `data/profile_draft.json`) yaz ve Pydantic doğrulamasıyla kaydet:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py save-profile data\profile_draft.json
     ```
   - Geçici `data/profile_draft.json` dosyasını silebilirsin (asıl dosya `data/profile.json` olacaktır).

3. **Şehir, Çalışma Şekli ve Tarama Ayarlarını Sor:**
   - Kullanıcıya sade biçimde (istersen `ask_question` ile) şu 4 tercihi sor (varsayılanları da öner):
     1. **Ofis / Yerel Şehirler:** Hangi şehirlerdeki ofis/hibrit ilanları görmek istiyorsun? *(Örn: `İstanbul` veya `Ankara, İzmir`; yalnızca Remote istiyorsan boş bırak)*
     2. **Çalışma Şekli Kapsamı:**
        - Yalnızca seçilen şehirlerdeki ofis ilanları mı kabul edilsin? *(Varsayılan: Evet)*
        - Türkiye ve Dünya geneli **Hybrid** ilanlar dahil edilsin mi? *(Varsayılan: Evet)*
        - Türkiye ve Dünya geneli **Remote** ilanlar dahil edilsin mi? *(Varsayılan: Evet)*
     3. **İlan Kaynakları:** Varsayılan `linkedin` dışında `indeed`, `himalayas`, `remotive`, `arbeitnow` kaynakları da açılsın mı?
     4. **Gün Penceresi:** Son kaç günlük ilanlar taransın? *(1–30 gün; varsayılan her bölge için 30 gün)*
   - Cevaplara göre tek komutla kaydet (örnek):
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py config --cities "İstanbul,Ankara" --only-target-cities true --include-hybrid true --include-global-remote true --sources linkedin --days 30
     ```
     *(Sadece Remote/Hybrid istendiyse `--cities "" --only-target-cities true` ver.)*

4. **Doğrulama ve İlk Tarama Teklifi:**
   - Ayarları kontrol etmek için çalıştır:
     ```powershell
     .\.venv\Scripts\python.exe scripts\ag_bridge.py stats
     ```
   - Kullanıcıya kurulumun tamamlandığını özetle:
     - Web panelini açmak için **`start.bat`** dosyasına çift tıklayabileceğini (`http://127.0.0.1:8000`) söyle.
     - İsterse hemen ilk ilan taraması ve puanlaması için **`/ilan-degerlendir`** çalıştırmayı teklif et.
