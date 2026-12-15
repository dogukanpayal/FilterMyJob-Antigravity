"""Çalışma şekli (In-Office / Hybrid / Remote) ve dinamik hedef şehir kural motoru."""

from __future__ import annotations

import re
import unicodedata

from app.models import RawJobListing, WorkMode, WorkModeDecision


_TR_TRANSLATION = str.maketrans({
    "ç": "c",
    "Ç": "c",
    "ğ": "g",
    "Ğ": "g",
    "ı": "i",
    "I": "i",
    "İ": "i",
    "ö": "o",
    "Ö": "o",
    "ş": "s",
    "Ş": "s",
    "ü": "u",
    "Ü": "u",
})


def fold_text(text: str) -> str:
    """Türkçe karakterleri güvenli biçimde küçük ASCII biçimine katlar."""
    if not text:
        return ""
    replaced = text.translate(_TR_TRANSLATION).lower()
    normalized = unicodedata.normalize("NFKD", replaced)
    stripped = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip()


_CITY_ALIASES: dict[str, tuple[str, ...]] = {
    "istanbul": (
        "istanbul",
        "kadikoy",
        "besiktas",
        "sisli",
        "levent",
        "maslak",
        "umraniye",
        "atasehir",
        "bakirkoy",
        "sariyer",
        "beyoglu",
        "uskudar",
        "maltepe",
        "pendik",
        "avrupa yakasi",
        "anadolu yakasi",
    ),
    "ankara": ("ankara", "cankaya", "yenimahalle", "kizilay", "bilkent", "odtu teknokent", "golbasi"),
    "izmir": ("izmir", "bornova", "konak", "karsiyaka", "bayrakli", "urla", "buca"),
    "adana": ("adana", "seyhan", "cukurova", "yuregir"),
    "mersin": ("mersin", "icel", "mezitli", "toroslar", "tarsus"),
    "bursa": ("bursa", "nilufer", "osmangazi"),
    "kocaeli": ("kocaeli", "gebze", "izmit"),
    "antalya": ("antalya", "muratpasa", "konyaalti"),
    "eskisehir": ("eskisehir", "tepebasi", "odunpazari"),
    "gaziantep": ("gaziantep", "sehitkamil", "sahinbey"),
    "konya": ("konya", "selcuklu"),
    "kayseri": ("kayseri", "melikgazi"),
}

_TURKEY_RE = re.compile(
    r"\b(?:turkey|turkiye|istanbul|ankara|izmir|adana|mersin|antalya|bursa|"
    r"kocaeli|gebze|kayseri|gaziantep|eskisehir|konya|sakarya|mugla|trabzon|"
    r"samsun|denizli|tekirdag|canakkale)\b"
    r"|(?:^|[\s,/-])tr(?:$|[\s,/-])"
)

_NEGATED_REMOTE_RE = re.compile(
    r"\b(?:not\s+(?:a\s+)?remote|no\s+remote|non[-\s]?remote|"
    r"uzaktan\s+degil|uzaktan\s+calisma\s+yok(?:tur)?|evden\s+calisma\s+yok(?:tur)?)\b"
)

_HYBRID_RE = re.compile(
    r"\b(?:hybrid|hibrit|karma\s+calisma|esnek\s+calisma)\b"
    r"|\b\d+\s*(?:days?|gun)\s*(?:a\s+week\s+|per\s+week\s+|haftada\s*)?(?:in[-\s]?office|on[-\s]?site|ofis(?:te|ten)?)\b"
    r"|\bhaftada\s+\d+\s+gun\s+ofis"
)

_REMOTE_HEADER_RE = re.compile(
    r"\b(?:remote|uzaktan|evden\s+calisma|work\s+from\s+home|wfh|telecommute|anywhere|100%\s*remote|fully\s*remote)\b"
)

_REMOTE_FALSE_TITLE_RE = re.compile(
    r"\bremote\s+(?:desktop|support|access|monitoring|sensing|control|hands)\b"
)

_REMOTE_DESC_RE = re.compile(
    r"\b(?:fully\s+remote|100%\s+remote|remote[-\s]first|work\s+from\s+anywhere|"
    r"work\s+from\s+home|remote\s+(?:position|role|opportunity|job|work)|"
    r"tam\s+zamanli\s+uzaktan|uzaktan\s+calisma(?:\s+imkani|\s+modeli)?|"
    r"evden\s+calisma(?:\s+imkani|\s+modeli)?)\b"
)

_IN_OFFICE_RE = re.compile(
    r"\b(?:on[_\-\s]?site|onsite|in[_\-\s]?office|ofisten|ofis\s+ici|ofisimizde|"
    r"yerinde\s+calisma|tam\s+zamanli\s+ofis|fiziksel\s+calisma|work\s+from\s+office)\b"
)

_VISA_OR_RESTRICT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\b(?:u\.?s\.?\s+citizens?\s+only|citizenship\s+required|security\s+clearance)\b"),
        "Vatandaşlık / güvenlik izni şartı belirtilmiş",
    ),
    (
        re.compile(
            r"\b(?:no\s+visa\s+sponsorship|unable\s+to\s+sponsor|without\s+(?:visa\s+)?sponsorship|"
            r"must\s+be\s+authorized\s+to\s+work\s+in\s+the\s+(?:u\.?s\.?|united\s+states|uk|eu|canada))\b"
        ),
        "Yerel çalışma izni şartı (vize sponsorluğu yok)",
    ),
    (
        re.compile(
            r"\b(?:must\s+reside\s+in|must\s+be\s+(?:based|located)\s+in|only\s+accepting\s+candidates\s+in)\b"
        ),
        "Belirli ülke/eyalette ikamet şartı var",
    ),
    (
        re.compile(r"\b(?:relocation\s+required|must\s+relocate)\b"),
        "Taşınma şartı belirtilmiş",
    ),
]


def matches_target_cities(
    location: str,
    country: str = "",
    city: str = "",
    target_cities: list[str] | None = None,
) -> bool:
    """Konum bilgisinin kullanıcının hedef şehirlerinden biriyle eşleşip eşleşmediğini denetler."""
    if not target_cities:
        return False
    combined = fold_text(" ".join([location, country, city]))
    if not combined:
        return False

    for raw_city in target_cities:
        primary = raw_city.split(",")[0].strip()
        folded_city = fold_text(primary)
        if not folded_city:
            continue
        aliases = _CITY_ALIASES.get(folded_city, (folded_city,))
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", combined):
                return True
        if folded_city == "mersin" and re.search(r"\byenisehir\s*[,/-]\s*mersin\b", combined):
            return True
    return False


def is_turkey(location: str, country: str = "", city: str = "") -> bool:
    """Konum bilgisinin Türkiye'ye ait olup olmadığını denetler."""
    combined = fold_text(" ".join([location, country, city]))
    return bool(_TURKEY_RE.search(combined))


def detect_visa_or_location_restriction(
    description: str,
    location: str,
    work_mode: WorkMode,
    in_target_cities: bool,
    in_turkey: bool,
) -> tuple[bool, str]:
    """İlan metninde gizli çalışma izni, ikamet veya şehir dışı ofis riski arar."""
    folded_desc = fold_text(description)
    notes: list[str] = []

    for pattern, label in _VISA_OR_RESTRICT_PATTERNS:
        if pattern.search(folded_desc):
            if label not in notes:
                notes.append(label)

    if work_mode == "hybrid" and not in_target_cities:
        if in_turkey:
            notes.append("Hedef şehirler dışı Türkiye Hybrid — ofis günü gerekebilir")
        else:
            notes.append("Yurt dışı Hybrid — fiziksel ofis ve çalışma izni gerekebilir")

    folded_loc = fold_text(location)
    if work_mode == "remote" and re.search(
        r"\b(?:us\s+only|usa\s+only|united\s+states\s+only|uk\s+only|canada\s+only|germany\s+only)\b",
        f"{folded_loc} {folded_desc[:800]}",
    ):
        msg = "Belirli tek ülkeye özel Remote ilanı olabilir"
        if msg not in notes:
            notes.append(msg)

    return (len(notes) > 0, " · ".join(notes[:2]))


def classify_work_mode(job: RawJobListing) -> WorkMode:
    """Ham ilanın çalışma şeklini meta veri, konum, başlık ve açıklamadan çıkarır."""
    meta_and_loc = fold_text(" ".join([job.source_work_type, job.location_raw]))
    title_clean = _REMOTE_FALSE_TITLE_RE.sub(" ", fold_text(job.title))
    header = f"{meta_and_loc} {title_clean}".strip()
    desc = fold_text(job.description)
    negated_in_desc = bool(_NEGATED_REMOTE_RE.search(desc))
    negated_in_header = bool(_NEGATED_REMOTE_RE.search(header))

    if _HYBRID_RE.search(meta_and_loc):
        return "hybrid"
    if _IN_OFFICE_RE.search(meta_and_loc):
        return "in_office"
    if not _NEGATED_REMOTE_RE.search(meta_and_loc) and _REMOTE_HEADER_RE.search(meta_and_loc):
        return "remote"

    if _HYBRID_RE.search(header) or _HYBRID_RE.search(desc[:2500]):
        return "hybrid"

    if not negated_in_header and (
        job.source_is_remote is True or _REMOTE_HEADER_RE.search(header)
    ):
        if _IN_OFFICE_RE.search(header):
            return "hybrid"
        return "remote"

    if _IN_OFFICE_RE.search(header):
        return "in_office"

    if not negated_in_desc and _REMOTE_DESC_RE.search(desc[:3000]):
        if _IN_OFFICE_RE.search(desc[:2000]):
            return "hybrid"
        return "remote"

    if _IN_OFFICE_RE.search(desc[:2500]):
        return "in_office"

    loc = fold_text(job.location_raw)
    if loc and loc not in {"worldwide", "anywhere", "global", "remote", "uzaktan"}:
        if len(desc) >= 20:
            return "in_office"
        return "unknown"

    return "unknown"


def evaluate_work_mode_policy(
    job: RawJobListing,
    target_cities: list[str] | None = None,
    only_target_cities_in_office: bool = True,
    include_hybrid: bool = True,
    include_global_remote: bool = True,
) -> WorkModeDecision:
    """Kullanıcının ayarladığı şehir ve çalışma şekli politikasını uygular."""
    cities = [c.strip() for c in (target_cities or []) if c.strip()]
    work_mode = classify_work_mode(job)
    in_target = matches_target_cities(job.location_raw, job.country, job.city, cities)
    in_tr = is_turkey(job.location_raw, job.country, job.city)
    visa_flag, visa_note = detect_visa_or_location_restriction(
        job.description, job.location_raw, work_mode, in_target, in_tr
    )

    if work_mode == "in_office":
        if not only_target_cities_in_office:
            return WorkModeDecision(
                work_mode="in_office",
                scope_category="local_office",
                rule_passed=True,
                rule_reason="Tüm şehirler açık olduğu için ofis ilanı kabul edildi.",
                visa_or_relocation_flag=visa_flag,
                visa_note=visa_note,
            )
        if in_target:
            return WorkModeDecision(
                work_mode="in_office",
                scope_category="local_office",
                rule_passed=True,
                rule_reason="Hedef şehir içi ofis ilanı kabul edildi.",
                visa_or_relocation_flag=visa_flag,
                visa_note=visa_note,
            )
        reason = (
            f"Ofisten çalışma yalnızca hedef şehirler ({', '.join(cities)}) için kabul ediliyor."
            if cities
            else "Hedef ofis şehri seçilmediği için ofisten çalışma elendi."
        )
        return WorkModeDecision(
            work_mode="in_office",
            scope_category="rejected_location",
            rule_passed=False,
            rule_reason=reason,
            visa_or_relocation_flag=False,
            visa_note="",
        )

    if work_mode == "hybrid":
        if not include_hybrid:
            return WorkModeDecision(
                work_mode="hybrid",
                scope_category="rejected_location",
                rule_passed=False,
                rule_reason="Hybrid ilanlar kullanıcı ayarlarında kapalı.",
            )
        if in_target:
            scope = "local_hybrid"
            reason = "Hedef şehir içi Hybrid ilanı kabul edildi."
        elif in_tr:
            scope = "tr_hybrid"
            reason = "Türkiye içi Hybrid ilanı kabul edildi."
        else:
            scope = "global_hybrid"
            reason = "Yurt dışı Hybrid ilanı kabul edildi (ofis katılımı kontrol edilmeli)."
        return WorkModeDecision(
            work_mode="hybrid",
            scope_category=scope,
            rule_passed=True,
            rule_reason=reason,
            visa_or_relocation_flag=visa_flag,
            visa_note=visa_note,
        )

    if work_mode == "remote":
        if in_tr:
            return WorkModeDecision(
                work_mode="remote",
                scope_category="tr_remote",
                rule_passed=True,
                rule_reason="Türkiye Remote ilanı kabul edildi.",
                visa_or_relocation_flag=visa_flag,
                visa_note=visa_note,
            )
        if not include_global_remote:
            return WorkModeDecision(
                work_mode="remote",
                scope_category="rejected_location",
                rule_passed=False,
                rule_reason="Dünya geneli Remote ilanlar kullanıcı ayarlarında kapalı.",
            )
        return WorkModeDecision(
            work_mode="remote",
            scope_category="global_remote",
            rule_passed=True,
            rule_reason="Dünya geneli Remote ilanı kabul edildi.",
            visa_or_relocation_flag=visa_flag,
            visa_note=visa_note,
        )

    if in_target:
        return WorkModeDecision(
            work_mode="unknown",
            scope_category="local_office",
            rule_passed=True,
            rule_reason="Hedef şehir konumlu ilan kabul edildi.",
            visa_or_relocation_flag=visa_flag,
            visa_note=visa_note,
        )

    return WorkModeDecision(
        work_mode="unknown",
        scope_category="needs_review",
        rule_passed=True,
        rule_reason="Çalışma şekli metinde net değil; inceleme / yapay zeka doğrulaması için tutuldu.",
        visa_or_relocation_flag=visa_flag,
        visa_note=visa_note,
    )
