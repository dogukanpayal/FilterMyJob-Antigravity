# FilterMyJob-Antigravity

**FilterMyJob**, giriş yapmadan **LinkedIn** (ve isteğe bağlı Indeed, Himalayas, Remotive, Arbeitnow) üzerinden iş ilanı çeken, kendi belirlediğin hedef şehirlerin ofis ilanları ile TR/Global Hybrid-Remote kurallarına göre süzen, **Antigravity** ile CV'ne göre değerlendirip yerel web panelinde sunan kişisel iş bulucudur.

## Gereksinimler (Windows)
- **Python 3.10+** (`python.org` üzerinden kurulumda **"Add Python to PATH"** kutucuğunu işaretleyin)
- **Antigravity** (ilk kurulum ve derin ilan puanlaması için; harici bir OpenAI/Gemini API anahtarı gerekmez)

## Kurulum ve Çalıştırma
1. Depoyu bilgisayarına klonla ve klasöre gir:
   ```powershell
   git clone https://github.com/dogukanpayal/FilterMyJob-Antigravity.git
   cd FilterMyJob-Antigravity
   ```
2. Bu proje klasörünü **Antigravity** ile açıp sohbete **`/kurulum`** yaz *(veya "ilk kurulumu yap" de)*.
   - Antigravity sizden CV'nizi (dosya yolu veya metin), hedef ofis şehirlerinizi *(veya yalnızca Remote/Hybrid tercihinizi)*, kaynakları ve gün penceresini alıp `data/profile.json` ile veritabanı ayarlarını otomatik hazırlar.
3. Web panelini açmak için [start.bat](start.bat) dosyasına çift tıklayın (veya `.\start.ps1` çalıştırın) → `http://127.0.0.1:8000`.
   - İlk çalıştırmada `.venv` sanal ortamı ve gerekli paketler otomatik kurulur.

## Günlük Kullanım
- **Web Panelinden:** `İlanları Tara` ile yeni ilanları çekebilir, `Aday Profili` veya `Ayarlar` çekmecesinden şehirlerini ve becerilerini dilediğin zaman güncelleyebilirsin.
- **Antigravity Sohbetinden:** **`/ilan-degerlendir`** veya *"son 7 günü LinkedIn'den tara"* yazarak bekleyen ilanları CV'ne göre puanlatıp doğrudan paneldeki **Sana Uygun / Elenenler** listelerini güncelleyebilirsin.

## İlan Havuzları
- **Sana Uygun:** Konum/çalışma şekli kuralına uygun + `60+` puan
- **Tüm Çekilenler:** Gizlenmemiş tüm ilanlar
- **İnceleme Bekleyen:** Henüz Antigravity derin değerlendirmesinden geçmemiş ilanlar
- **Hedef Şehirler / TR Remote / Global Remote / Hybrid:** Kapsam bazlı hızlı sekmeler
- **Elenenler:** Hedef şehir dışı ofis ilanları veya `<40` puan alanlar
