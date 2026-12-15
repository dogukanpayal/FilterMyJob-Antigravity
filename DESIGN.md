# TASARIM SÖZLEŞMESİ (DESIGN.md)
*Bu dosya projenin görsel anayasasıdır. Tüm UI geliştiricileri, alt ajanlar ve denetçiler stil kaymasını (Style Drift) önlemek için bu sözleşmeye uymakla yükümlüdür.*

**Proje Adı:** `FilterMyJob` (`FilterMyJob-Antigravity` — CV Odaklı Kişisel İş Bulucu)  
**Son Güncelleme:** `2026-12-06`  
**Hedef Kırılımlar:** `375px` (Mobil) / `768px` (Tablet) / `1280px+` (Masaüstü)

---

## 1. 📐 Estetik Kimlik & 4 Satırlık Tasarım Tezi

1. **Bağlam & Hedef Kitle:** LinkedIn ana motoruyla (ve isteğe bağlı açık remote panolarıyla) kullanıcının seçtiği hedef şehirlerin ofis ilanları ile TR/Dünya geneli hybrid ve remote ilanları bölge bazlı ayarlanabilir gün pencerelerinde toplayan, aday profiline göre uyum puanı ölçüp **Sana Uygun** ve **Elenenler** olarak sade biçimde listeleyen kişisel kariyer masası; birincil eylem ilanları hızla süzüp **İlana Git** ile başvuruya geçmek.
2. **Estetik Arketip:** **Rafine Kurumsal / Editoryal Masa** — Sıcak taş-kâğıt zemin (`OKLCH` düşük doygunluk), yüksek mürekkep kontrastı, keskin `1px` yapısal sınırlar ve master-detail "İlan Dosyası" yerleşimi.
3. **Tipografi Eşleşmesi:** Başlıklarda `Fraunces` (`600`/`700`), gövde ve form elemanlarında `Plus Jakarta Sans` (`400`/`500`/`600`), uyum puanları, tarihler ve metriklerde `JetBrains Mono` (`tabular-nums`).
4. **Tek İmza Görsel Detay:** **Dikey Uyum Cetveli & İhtimal Ölçeri (Vertical Fit Rail)** — Soldaki her ilan satırının sol kenarında `0–100` işe alınma ihtimaline göre dolan `3px` dikey şerit ve sağ inceleme panelinde CV eşleşme/eksik beceri ile çalışma izni uyarılarını net ayıran editoryal karar şeridi.

---

## 2. 🔤 Tipografi Ölçeği & Font Çiftleri

* **Başlık (Display/Heading):** `Fraunces`, `Georgia`, serif *(Ağırlık: `700`)*
* **Gövde (Body):** `Plus Jakarta Sans`, `'Segoe UI'`, sans-serif *(Ağırlık: `400` / `500` / `600`, uzun metinlerde maks. `68ch`)*
* **Veri / Kod (Monospace):** `JetBrains Mono`, `'Cascadia Mono'`, Consolas, monospace *(`font-variant-numeric: tabular-nums`)*

| Rol | Boyut / Ölçek | Satır Yüksekliği | Ağırlık | Harf Aralığı | Kullanım Notu |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Marka / Panel Başlığı** | `1.375rem (22px)` | `1.15` | `700` | `-0.02em` | Üst komut çubuğu logosu |
| **H1 / İlan Dosyası Başlığı** | `clamp(1.35rem, 2.2vw, 1.75rem)` | `1.2` | `700` | `-0.02em` | Seçili ilan başlığı |
| **H2 / Bölüm Başlığı** | `1.0625rem (17px)` | `1.3` | `600` | `-0.01em` | Çekmece ve inceleme alt başlıkları |
| **Body / Gövde** | `0.9375rem (15px)` | `1.6` | `400` | `0` | İlan özeti, açıklamalar ve form alanları |
| **Caption / Etiket** | `0.75rem (12px)` | `1.4` | `500` | `0.03em` | Çalışma şekli, kaynak ve durum rozetleri |

---

## 3. 🎨 Semantik Renk & Yüzey Tokenları (60-30-10 & WCAG AA)

* **60-30-10 Bütçesi:** `%60 --bg` (Sıcak kâğıt beyazı) · `%30 --surface` (Keten panel yüzeyi) · `%10 --accent` (Akdeniz koyu petrol/teal vurgu)
* **WCAG AA Kontrast:** `--text`/`--bg` ve `--accent-fg`/`--accent` en az **`4.5:1`** doğrulanır.

| Token | Light Mode (`OKLCH`) | Dark Mode (`OKLCH`) | Rol & Kontrast Notu |
| :--- | :--- | :--- | :--- |
| `--bg` | `oklch(0.982 0.005 85)` | `oklch(0.155 0.012 245)` | %60 Dominant arka plan |
| `--surface` | `oklch(0.952 0.007 85)` | `oklch(0.205 0.014 245)` | %30 İkincil panel / kenar yüzeyi |
| `--surface-elevated` | `oklch(0.996 0.002 85)` | `oklch(0.235 0.015 245)` | Aktif detay dosyası ve modal yüzeyi |
| `--border` | `oklch(0.865 0.009 85)` | `oklch(0.315 0.014 245)` | `1px` yapısal ayırıcı çizgi |
| `--text` | `oklch(0.195 0.014 250)` | `oklch(0.942 0.006 85)` | Ana metin (`> 11:1` kontrast) |
| `--muted` | `oklch(0.45 0.012 250)` | `oklch(0.735 0.010 245)` | Yardımcı metin (`>= 5.0:1` kontrast) |
| `--accent` | `oklch(0.44 0.125 192)` | `oklch(0.68 0.135 190)` | %10 Birincil vurgu (Akdeniz Petrol) |
| `--accent-fg` | `oklch(0.99 0.002 85)` | `oklch(0.155 0.012 245)` | Vurgu üzerindeki metin (`>= 4.8:1`) |
| `--success` | `oklch(0.44 0.13 152)` | `oklch(0.70 0.14 152)` | Yüksek uyum (>=75) |
| `--warning` | `oklch(0.52 0.14 68)` | `oklch(0.75 0.14 72)` | Orta uyum / Çalışma izni uyarısı |
| `--danger` | `oklch(0.48 0.17 24)` | `oklch(0.68 0.17 24)` | Hata / Düşük uyum |

---

## 4. 📏 Boşluk, Izgara Ritmi & Erişilebilirlik (4px / 8px Grid)

* **Boşluk Skalası:** `4px`, `8px`, `12px`, `16px`, `24px`, `32px`, `48px`
* **Köşe Yarıçapı (`border-radius`):** `6px` (buton/etiket), `10px` (dış dosya çerçevesi) — yumuşak ama keskin editoryal disiplin.
* **Yüzey Hiyerarşisi:** Kart içinde kart (nested card) kesinlikle yasaktır; iç bölümler yalnızca `1px solid var(--border)` çizgileri ve boşlukla ayrılır.
* **Erişilebilirlik & Mobil Taban:**
  - Tüm etkileşimli elemanlarda `2px solid var(--accent)` ile belirgin `:focus-visible` halkası.
  - `@media (prefers-reduced-motion: reduce)` ile geçiş ve animasyonların kapatılması.
  - `375px` mobil genişlikte sıfır yatay taşma (`overflow-x: hidden` değil, doğal esnek düzenle sıfır taşma) ve minimum `44px` dokunma yüksekliği.

---

## 5. 🖥️ 4 Zorunlu Ekran Durumu (Screen States)

| Durum | Görsel & Davranış Tanımı |
| :--- | :--- |
| **`loading`** | Sabit yükseklikli ince iskelet satırları (CLS sıfır) + üst tarama durum çubuğu |
| **`empty`** | Aday profili yoksa net "Aday Profilini Aç" yönlendirmesi; filtre sonucu 0 ise "Filtreleri Sıfırla" / "İlanları Tara" aksiyonu |
| **`error`** | Kaynak/sunucu hatası için net Türkçe mesaj ve tek tık "Tekrar Dene" butonu |
| **`populated`** | Sol listede dikey uyum cetvelli ilan akışı, sağda `Antigravity Onaylı` / `Profil Ön Eşleşmesi` puanı, beceri eşleşmeleri, elenme/vize uyarısı ve başvuru takibi |

---

## 6. 🚫 Projeye Özel Yasaklar (Anti-Slop Guardrails)

* **Evrensel Yasaklar:** `Inter`/`Roboto`/`Arial`/`Helvetica` veya çıplak `system-ui` fontları; mor/indigo/pembe gradient ve neon glow; SaaS pill-badge hero + 3'lü kart dizilimi; kart içinde kart; UI ikonu yerine emoji (`🚀`, `✨`, `🔥`, `💡`); tüm butonlarda `→` oku yasaktır.
* **Projeye Özel Kısıtlar:** İlan açıklamaları asla ham HTML (`innerHTML`) olarak basılmaz; yalnızca temizlenmiş düz metin veya güvenli DOM metin düğümleriyle (`textContent`) gösterilir. Harici API anahtarı veya otomatik CV tahminci alanları arayüzde barındırılmaz.

---

## 7. ✅ Takas Testi (Swap Test) Onayı

- [x] **Sektör Özgünlüğü:** İlan listesi dikey uyum cetveli, dinamik hedef şehir ofis vs Remote/Hybrid sınıflandırması ve CV beceri eşleşme dosyası bu ürüne özgüdür.
- [x] **İmza Detay:** Dikey Uyum Cetveli + Split Dossier yapısı tutarlı uygulanır.
- [x] **Klişe Temizliği:** Klişe kara listesindeki hiçbir unsur yoktur.
- [x] **Kalite Tabanı:** WCAG AA, `:focus-visible`, `prefers-reduced-motion`, `375px` mobil düzen ve 4 ekran durumu eksiksiz sağlanır.
