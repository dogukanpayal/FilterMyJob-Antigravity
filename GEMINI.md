# FilterMyJob-Antigravity — Antigravity Çalışma Rehberi

Bu proje, giriş yapmadan LinkedIn (ve isteğe bağlı açık remote panolar) üzerinden iş ilanı toplayan, kullanıcının hedef şehir ve uzaktan/hibrit kurallarına göre süzen ve **Antigravity** ile aday profiline göre puanlayıp yerel web panelinde (`http://127.0.0.1:8000`) sunan kişisel iş bulma aracıdır.

## İlk Açılış ve Kurulum Kontrolü (Önemli)
Kullanıcı Antigravity ile ilk kez bu proje klasörünü açtığında:
1. `data/profile.json` dosyasının var olup olmadığını kontrol et.
2. Eğer `data/profile.json` yoksa veya kullanıcı ilk kurulum istiyorsa hemen **`.agents/skills/kurulum/SKILL.md`** (`/kurulum`) yeteneğini okuyup uygula; kullanıcıdan CV'sini, hedef şehirlerini, remote/hybrid tercihlerini ve tarama kaynaklarını sade Türkçe sorularla toplayıp sistemi sıfırdan yapılandır.

## Günlük Komutlar (`scripts/ag_bridge.py`)
Windows üzerinde sanal ortam Python'u `.venv\Scripts\python.exe` ile çalışır:
- Durum ve aktif şehir/profil özeti:
  `.\.venv\Scripts\python.exe scripts\ag_bridge.py stats`
- Hedef şehir, gün ve kaynak ayarlarını güncelleme:
  `.\.venv\Scripts\python.exe scripts\ag_bridge.py config --cities "İstanbul,Ankara" --days 30 --sources linkedin`
  *(Yalnızca Remote/Hybrid için `--cities ""` verilir.)*
- Yeni ilanları tarayıp inceleme paketi çıkarma:
  `.\.venv\Scripts\python.exe scripts\ag_bridge.py scan-and-export --out data\pending_for_ag.json --limit 60`
- Panelde zaten çekilmiş bekleyen ilanları çıkarma:
  `.\.venv\Scripts\python.exe scripts\ag_bridge.py export-pending --out data\pending_for_ag.json --limit 60`
- Değerlendirmeleri veritabanına yazma:
  `.\.venv\Scripts\python.exe scripts\ag_bridge.py apply-evaluations data\ag_evaluations.json`

## Kalite ve Güvenlik Kuralları
- **Gizlilik:** `data/`, `.env`, `*.db`, `*.pdf`, `*.docx` dosyalarını asla paylaşma veya repoya ekleme.
- **Gerçekçilik:** Adayın gerçek deneyimi (`experience_years`, `seniority_level`) ile ilanın istediği yıl/kıdem şartını dürüstçe kıyasla; şişirme puan verme.
- **Veri Koruma:** `scoring_engine = 'antigravity'` ile işaretlenmiş derin değerlendirmeler yeniden taramalarda otomatik olarak korunur.
- **XSS Güvenliği:** Web arayüzünde (`app/static/app.js`) harici ilan verileri asla `innerHTML` ile basılmaz (`textContent` kullanılır).
